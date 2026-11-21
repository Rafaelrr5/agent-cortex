"""Testes da logica de merge (sem rede, sem ssh): python test_hermes_link.py"""
import base64
import json
import unittest

import hermes_link as hl


def row(cid, at, rt, exp=0, status=None, source="manual:hermes_pkce"):
    return {"id": cid, "label": cid, "auth_type": "oauth", "source": source,
            "access_token": at, "refresh_token": rt, "expires_at_ms": exp, "last_status": status}


def jwt(exp):
    body = base64.urlsafe_b64encode(json.dumps({"exp": exp}).encode()).decode().rstrip("=")
    return f"h.{body}.s"


class Merge(unittest.TestCase):
    def test_conta_so_de_um_lado_vai_para_o_outro(self):
        to_l, to_r, probs = hl.merge_creds({"anthropic": [row("a", "x", "y")]}, {})
        self.assertEqual([r["id"] for r in to_r["anthropic"]], ["a"])
        self.assertEqual(to_l, {})
        self.assertEqual(probs, [])

    def test_par_igual_nao_mexe(self):
        self.assertEqual(hl.merge_creds({"anthropic": [row("a", "x", "y", 5)]},
                                        {"anthropic": [row("a", "x", "y", 5)]})[:2], ({}, {}))

    def test_mais_novo_vence(self):
        to_l, to_r, _ = hl.merge_creds({"anthropic": [row("a", "x1", "y1", 100)]},
                                       {"anthropic": [row("a", "x2", "y2", 200)]})
        self.assertEqual(to_l["anthropic"][0]["access_token"], "x2")
        self.assertEqual(to_l["anthropic"][0]["_base"], ("x1", "y1"))
        self.assertEqual(to_r, {})

    def test_viva_vence_morta_mesmo_mais_nova(self):
        to_l, to_r, probs = hl.merge_creds({"anthropic": [row("a", "x1", "y1", 900, "dead")]},
                                           {"anthropic": [row("a", "x2", "y2", 200)]})
        self.assertEqual(to_l["anthropic"][0]["access_token"], "x2")
        self.assertEqual(probs, [])

    def test_morta_dos_dois_lados_vira_aviso(self):
        _, _, probs = hl.merge_creds({"anthropic": [row("a", "x1", "y1", 1, "dead")]},
                                     {"anthropic": [row("a", "x2", "y2", 2, "dead")]})
        self.assertEqual(len(probs), 1)

    def test_expiracao_do_jwt_codex(self):
        to_l, _, _ = hl.merge_creds({"openai-codex": [row("c", jwt(100), "r1")]},
                                    {"openai-codex": [row("c", jwt(200), "r2")]})
        self.assertEqual(to_l["openai-codex"][0]["refresh_token"], "r2")

    def test_contas_emprestadas_ficam_de_fora(self):
        self.assertFalse(hl.own_row(row("cc", "x", "y", source="claude_code")))


class Files(unittest.TestCase):
    def test_plano(self):
        push, pull, skipped = hl.plan_files(
            {"a": [10, 1], "b": [10, 1], "c": [50, 1], "big": [99, hl.MAX_FILE + 1]},
            {"a": [11, 1], "c": [10, 1], "d": [5, 1], "big": [1, 1]})
        self.assertEqual((push, pull, skipped), (["b", "c"], ["d"], ["big"]))


class Tombstones(unittest.TestCase):
    """Conta apagada de proposito num lado some do outro e nao volta pelo merge."""

    def setUp(self):
        import sys
        import tempfile
        import time
        import types
        from pathlib import Path
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.now = time.time()
        rows = {"anthropic": [types.SimpleNamespace(id="keep", label="academy"),
                              types.SimpleNamespace(id="dup", label="academy")]}

        class Pool:
            def __init__(self, p):
                self.rows = rows.setdefault(p, [])

            def entries(self):
                return list(self.rows)

            def resolve_target(self, cid):
                for i, e in enumerate(self.rows, 1):
                    if e.id == cid:
                        return i, e, None
                return None, None, "nope"

            def remove_index(self, i):
                return self.rows.pop(i - 1)

        fake = types.ModuleType("agent.credential_pool")
        fake.load_pool = Pool
        saved = {k: sys.modules.get(k) for k in ("agent", "agent.credential_pool")}
        sys.modules["agent"] = types.ModuleType("agent")
        sys.modules["agent.credential_pool"] = fake
        self.addCleanup(lambda: [sys.modules.pop(k, None) if v is None else sys.modules.__setitem__(k, v)
                                 for k, v in saved.items()])
        self.rows = rows
        self.old = (hl.TOMBS, hl.auth_api)
        hl.TOMBS = Path(tmp.name) / "state" / "cred-tombstones.json"
        hl.auth_api = lambda: None
        self.addCleanup(lambda: setattr(hl, "TOMBS", self.old[0]) or setattr(hl, "auth_api", self.old[1]))

    def test_lapide_do_outro_lado_apaga_aqui_e_fica_gravada(self):
        gone = hl.apply_tombs({"anthropic": {"dup": self.now}})
        self.assertEqual(gone, ["anthropic:academy"])
        self.assertEqual([e.id for e in self.rows["anthropic"]], ["keep"])
        self.assertIn("dup", hl.load_tombs()["anthropic"])  # vai junto para o outro lado na mesma rodada

    def test_lapide_velha_expira(self):
        hl.apply_tombs({"anthropic": {"dup": self.now - hl.TOMB_TTL - 10}})
        self.assertEqual(hl.load_tombs().get("anthropic", {}), {})
        self.assertEqual(len(self.rows["anthropic"]), 2)


if __name__ == "__main__":
    unittest.main()
