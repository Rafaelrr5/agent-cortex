import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest

SCRIPT = Path(__file__).with_name("oauth_keepalive.py")

# Pool falso no lugar de agent.credential_pool do Hermes: le as contas de pool.json
# e grava em calls.json cada refresh pedido. Nenhuma rede, nenhuma conta real.
FAKE_POOL = textwrap.dedent('''
    import json, os
    from types import SimpleNamespace
    STATUS_DEAD, STATUS_EXHAUSTED = "dead", "exhausted"
    ROOT = os.path.dirname(os.path.dirname(__file__))
    def _calls(add=None):
        p = os.path.join(ROOT, "calls.json")
        c = json.load(open(p)) if os.path.exists(p) else []
        if add: c.append(add); json.dump(c, open(p, "w"))
        return c
    class Pool:
        def __init__(self, provider, rows):
            self.provider = provider
            self.rows = [SimpleNamespace(**r) for r in rows]
        def entries(self):
            return self.rows
        def resolve_target(self, cid):
            for i, r in enumerate(self.rows, 1):
                if r.id == cid:
                    return i, r, None
            return None, None, "nope"
        def remove_index(self, i):
            gone = self.rows.pop(i - 1)
            p = os.path.join(ROOT, "pool.json")
            data = json.load(open(p))
            data[self.provider] = [r for r in data[self.provider] if r["id"] != gone.id]
            json.dump(data, open(p, "w"))
            return gone
        def try_refresh_matching(self, credential_id):
            _calls(credential_id)
            row = next(r for r in self.rows if r.id == credential_id)
            if row.refresh_result == "raise":
                raise RuntimeError("boom")
            row.last_status = row.refresh_result
            row.last_error_reason = "invalid_grant" if row.refresh_result == "dead" else None
            return row
    def load_pool(provider):
        data = json.load(open(os.path.join(ROOT, "pool.json")))
        if provider not in data:
            raise KeyError(provider)
        return Pool(provider, data[provider])
''')


def row(id, label, **kw):
    base = dict(id=id, label=label, source="manual:hermes_pkce", auth_type="oauth", refresh_token="rt",
                last_status="ok", last_error_reason=None, extra={}, refresh_result="ok")
    base.update(kw)
    return base


def jwt_token(acct, exp_in=36000):
    import base64, time
    claims = {"exp": int(time.time()) + exp_in, "https://api.openai.com/auth": {"chatgpt_account_id": acct}}
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return f"h.{body}.s"


class Keepalive(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR"))
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "agent").mkdir()
        (self.root / "agent" / "__init__.py").write_text("")
        (self.root / "agent" / "credential_pool.py").write_text(FAKE_POOL)
        self.home = self.root / "home"
        self.home.mkdir()

    def run_cli(self, pool, *args, path=None):
        (self.root / "pool.json").write_text(json.dumps(pool))
        env = dict(os.environ, HERMES_AGENT_DIR=str(self.root), HERMES_HOME=str(self.home))
        if path is not None:
            env["PATH"] = path
        r = subprocess.run([sys.executable, "-B", str(SCRIPT), *args], capture_output=True, text=True,
                           env=env, timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.assertEqual(r.returncode if not args else 0, 0, r.stderr)
        return r

    def calls(self):
        p = self.root / "calls.json"
        return json.loads(p.read_text()) if p.exists() else []

    def test_healthy_accounts_are_refreshed_silently(self):
        r = self.run_cli({"anthropic": [row("a1", "work"), row("a2", "backup")],
                          "openai-codex": [row("c1", "gpt")]})
        self.assertEqual(r.stdout, "")
        self.assertEqual(self.calls(), ["a1", "a2", "c1"])

    def test_dead_and_failed_refresh_alert(self):
        r = self.run_cli({"anthropic": [row("a1", "old", last_status="dead", last_error_reason="invalid_grant"),
                                        row("a2", "dies", refresh_result="dead"),
                                        row("a3", "crash", refresh_result="raise")],
                          "openai-codex": []})
        self.assertIn("anthropic 'old' esta morta (invalid_grant)", r.stdout)
        self.assertIn("anthropic 'dies' nao renovou (invalid_grant)", r.stdout)
        self.assertIn("anthropic 'crash' nao renovou (RuntimeError)", r.stdout)
        self.assertEqual(self.calls(), ["a2", "a3"])  # a conta ja morta nao gasta refresh

    def test_same_alert_only_once_a_day_new_problem_right_away(self):
        dead = {"anthropic": [row("a1", "old", last_status="dead", last_error_reason="invalid_grant")], "openai-codex": []}
        self.assertIn("'old' esta morta", self.run_cli(dead).stdout)
        self.assertEqual(self.run_cli(dead).stdout, "")  # hora seguinte: mesmo aviso, calado
        dead["anthropic"].append(row("a2", "new", last_status="dead", last_error_reason="invalid_grant"))
        self.assertIn("'new' esta morta", self.run_cli(dead).stdout)

    def test_skips_exhausted_borrowed_apikey_and_disabled(self):
        r = self.run_cli({"anthropic": [row("a1", "cooldown", last_status="exhausted"),
                                        row("a2", "claude_code", source="claude_code"),
                                        row("a3", "key", auth_type="api_key"),
                                        row("a4", "off", extra={"disabled": True})],
                          "openai-codex": [row("c1", "gpt")]})
        self.assertEqual(r.stdout, "")
        self.assertEqual(self.calls(), ["c1"])

    def test_unreadable_provider_is_reported_not_fatal(self):
        r = self.run_cli({"anthropic": [row("a1", "work")]})
        self.assertIn("openai-codex: nao consegui ler as contas (KeyError)", r.stdout)
        self.assertEqual(self.calls(), ["a1"])

    def test_duplicate_login_of_same_account_is_removed_and_buried(self):
        same = jwt_token(acct="acc-1")
        r = self.run_cli({"anthropic": [],
                          "openai-codex": [row("c1", "main", access_token=same, priority=0),
                                           row("c2", "relogin", access_token=same, priority=1),
                                           row("c3", "other", access_token=jwt_token(acct="acc-2"), priority=2)]})
        self.assertIn("openai-codex 'relogin' (id c2): login repetido da mesma conta, removido; fica 'main'", r.stdout)
        self.assertEqual(self.calls(), ["c1", "c3"])  # a duplicata nao gasta refresh
        tombs = json.loads((self.home / "state" / "cred-tombstones.json").read_text())
        self.assertEqual(list(tombs["openai-codex"]), ["c2"])
        r2 = self.run_cli(json.loads((self.root / "pool.json").read_text()))
        self.assertEqual(r2.stdout, "")  # segunda rodada: nada a fazer, nada a dizer

    def test_dead_twin_by_label_goes_live_one_stays(self):
        r = self.run_cli({"anthropic": [row("a1", "academy", priority=2),
                                        row("a2", "academy", last_status="dead", last_error_reason="invalid_grant", priority=1)],
                          "openai-codex": []})
        self.assertIn("'academy' (id a2): login repetido", r.stdout)
        self.assertNotIn("esta morta", r.stdout)  # a gemea morta sumiu: nao vira pedido de login
        self.assertEqual(self.calls(), ["a1"])

    def test_exhausted_with_expired_token_is_refreshed(self):
        r = self.run_cli({"anthropic": [], "openai-codex": [
            row("c1", "cool", last_status="exhausted", access_token=jwt_token(acct="x", exp_in=3600)),
            row("c2", "stale", last_status="exhausted", access_token=jwt_token(acct="y", exp_in=-3600))]})
        self.assertEqual(r.stdout, "")
        self.assertEqual(self.calls(), ["c2"])

    def test_install_copies_script_without_hermes_on_path(self):
        r = self.run_cli({}, "--install", path=str(self.root / "empty-bin"))
        dest = self.home / "scripts" / "oauth_keepalive.py"
        self.assertTrue(dest.is_file())
        self.assertEqual(dest.read_bytes(), SCRIPT.read_bytes())
        self.assertEqual(r.returncode, 1)
        self.assertIn("crie o cron manualmente", r.stdout)


class ExpiresIn(unittest.TestCase):
    def test_anthropic_e_jwt(self):
        import base64, importlib.util, json as _j, time as _t, types
        spec = importlib.util.spec_from_file_location("ok_mod", SCRIPT)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        soon = types.SimpleNamespace(expires_at_ms=int((_t.time() + 600) * 1000), access_token="x")
        self.assertAlmostEqual(mod.expires_in_min(soon), 10, delta=1)
        body = base64.urlsafe_b64encode(_j.dumps({"exp": int(_t.time()) + 7200}).encode()).decode().rstrip("=")
        jwt = types.SimpleNamespace(expires_at_ms=0, access_token=f"h.{body}.s")
        self.assertAlmostEqual(mod.expires_in_min(jwt), 120, delta=1)


if __name__ == "__main__":
    unittest.main()
