"""Mantem vivas as contas OAuth do Hermes (Claude, ChatGPT/Codex) e avisa quando uma morre.

Por que existe: o refresh token de uma conta que fica dias sem uso expira
(HTTP 400 invalid_grant, "Refresh token expired"). Com a estrategia fill_first
as contas reserva ficam paradas e morrem em silencio; quando o failover precisa
delas, nao ha nada. Um refresh diario renova o par de tokens de cada conta.

Uso:
  python oauth_keepalive.py                       verifica e renova (modo cron)
  python oauth_keepalive.py --install [--deliver telegram] [--at "10 4 * * *"]
                                                  copia para HERMES_HOME/scripts e cria o cron

Saida do modo cron: stdout vazio = tudo ok (o cron fica em silencio);
stdout com texto = aviso de conta morta para o dono.

Opcional: HERMES_HOME/scripts/oauth_keepalive.json com
  {"forward_ssh": "usuario@host", "ssh_key": "/caminho/da/chave"}
repassa o aviso por ssh para outra maquina rodar `hermes send` (util quando
esta maquina nao tem gateway de mensagens).
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

PROVIDERS = ("anthropic", "openai-codex")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# Sem isto o bootstrap do Hermes pode relancar o script noutro interpretador ao importar o core
# (rodado a mao no servidor, o filho nem acha o ruamel). Este script nunca instala dependencias.
os.environ.setdefault("HERMES_DISABLE_LAZY_INSTALLS", "1")


def hermes_home() -> Path:
    env = os.environ.get("HERMES_HOME", "").strip()
    if env:
        return Path(env)
    local = os.environ.get("LOCALAPPDATA", "").strip()
    if os.name == "nt" and local:
        return Path(local) / "hermes"
    return Path.home() / ".hermes"


def load_pool_api():
    agent_dir = os.environ.get("HERMES_AGENT_DIR", "").strip() or str(hermes_home() / "hermes-agent")
    sys.path.insert(0, agent_dir)
    from agent.credential_pool import STATUS_DEAD, STATUS_EXHAUSTED, load_pool
    return load_pool, STATUS_DEAD, STATUS_EXHAUSTED


def expires_in_min(e) -> float:
    """Minutos ate o access token vencer (JWT do Codex ou expires_at_ms da Anthropic)."""
    ms = int(getattr(e, "expires_at_ms", 0) or 0)
    tok = getattr(e, "access_token", "") or ""
    if tok.count(".") == 2:
        try:
            body = tok.split(".")[1]
            ms = max(ms, int(json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))).get("exp") or 0) * 1000)
        except (ValueError, TypeError):
            pass
    return (ms / 1000 - time.time()) / 60 if ms else 0.0


def token_expired(e) -> bool:
    """Validade conhecida e ja passada. Conta em cooldown com token vencido precisa de refresh,
    senao o refresh token morre parado (visto: Codex 'exhausted' 12 dias sem renovar)."""
    has_expiry = bool(getattr(e, "expires_at_ms", 0)) or (getattr(e, "access_token", "") or "").count(".") == 2
    return has_expiry and expires_in_min(e) <= 0


def check(providers=PROVIDERS, within: float = 0) -> list[str]:
    load_pool, dead, exhausted = load_pool_api()
    problems: list[str] = []
    for provider in providers:
        try:
            pool = load_pool(provider)
        except Exception as exc:  # pool ilegivel: avisa e segue para o proximo
            problems.append(f"{provider}: nao consegui ler as contas ({type(exc).__name__})")
            continue
        for e in pool.entries():
            # So contas que o proprio Hermes logou; emprestadas (claude_code, gh_cli) e chaves de API ficam de fora.
            if not str(e.source or "").startswith("manual") or e.auth_type != "oauth" or not e.refresh_token:
                continue
            if (getattr(e, "extra", None) or {}).get("disabled"):
                continue
            if e.last_status == dead:
                problems.append(f"{provider} '{e.label}' esta morta ({e.last_error_reason or 'dead'})")
                continue
            if e.last_status == exhausted and not token_expired(e):
                continue  # em cooldown de cota: o refresh apagaria o cooldown. So renova se o token ja venceu.
            if within and expires_in_min(e) > within:
                continue  # ainda longe de vencer: renovar agora so gastaria o par (ver --within)
            err = None
            try:
                r = pool.try_refresh_matching(credential_id=e.id)
            except Exception as exc:
                r, err = None, type(exc).__name__
            if r is None or r.last_status == dead:
                why = err or (r.last_error_reason if r else None) or "refresh falhou"
                problems.append(f"{provider} '{e.label}' nao renovou ({why})")
    return problems


# ---------- manutencao: login repetido e token revogado ----------

TOMB_TTL = 30 * 86400


def own(e) -> bool:
    """So contas que o proprio Hermes logou; emprestadas (claude_code, gh_cli) e chaves de API ficam de fora."""
    return str(e.source or "").startswith("manual") and e.auth_type == "oauth" and bool(e.refresh_token)


def _jwt(tok: str) -> dict:
    try:
        body = tok.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    except (IndexError, ValueError, TypeError):
        return {}


def account_of(provider: str, e) -> tuple[str | None, bool]:
    """(identidade da conta, token revogado?). Identidade None = nao deu para saber (token morto)."""
    tok = getattr(e, "access_token", "") or ""
    if not tok:
        return None, False
    if provider == "openai-codex":
        auth = _jwt(tok).get("https://api.openai.com/auth") or {}
        return (auth.get("chatgpt_account_id") or auth.get("user_id")), False
    if provider == "anthropic":
        import urllib.error
        import urllib.request
        req = urllib.request.Request("https://api.anthropic.com/api/oauth/profile", headers={
            "Authorization": f"Bearer {tok}", "anthropic-beta": "oauth-2025-04-20",
            "User-Agent": "claude-cli/2.1.0 (external, cli)"})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return (json.loads(r.read()).get("account") or {}).get("uuid"), False
        except urllib.error.HTTPError as exc:
            # 401 com o token ainda dentro da validade = revogado do lado do provedor.
            return None, exc.code == 401 and expires_in_min(e) > 5
        except Exception:
            return None, False
    return None, False


def bury(provider: str, cid: str) -> None:
    """Lapide lida pelo hermes_link.py: a conta apagada aqui some tambem da outra maquina."""
    path = hermes_home() / "state" / "cred-tombstones.json"
    try:
        tombs = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        tombs = {}
    cut = time.time() - TOMB_TTL
    tombs = {p: {i: t for i, t in ids.items() if t > cut} for p, ids in tombs.items() if isinstance(ids, dict)}
    tombs.setdefault(provider, {})[cid] = time.time()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(tombs, indent=1), encoding="utf-8")


def maintain(providers=PROVIDERS) -> tuple[list[str], list[str]]:
    """Remove login repetido da MESMA conta (fica a melhor linha) e acusa token revogado.

    Login repetido nasce de refazer o login de uma conta que ja estava no pool: vira duas
    linhas com a mesma quota, o failover cai na mesma conta e a tela de credenciais suja.
    Devolve (avisos do que foi feito, problemas que precisam de login)."""
    load_pool, dead, _ = load_pool_api()
    notes: list[str] = []
    problems: list[str] = []
    for provider in providers:
        try:
            pool = load_pool(provider)
        except Exception:
            continue  # check() ja avisa pool ilegivel
        rows = [e for e in pool.entries() if own(e) and not (getattr(e, "extra", None) or {}).get("disabled")]
        who, revoked = {}, set()
        for e in rows:
            ident, rev = account_of(provider, e)
            who[e.id] = ident
            if rev:
                revoked.add(e.id)
        by_label = {e.label: who[e.id] for e in rows if who[e.id]}
        groups: dict = {}
        for e in rows:
            key = who[e.id] or by_label.get(e.label) or ("label", e.label)
            groups.setdefault(key, []).append(e)
        removed = set()
        for same in groups.values():
            if len(same) < 2:
                continue
            keep = min(same, key=lambda e: (e.last_status == dead, e.id in revoked, getattr(e, "priority", 0)))
            for e in same:
                if e is keep:
                    continue
                index, matched, _ = pool.resolve_target(e.id)
                if matched is None or pool.remove_index(index) is None:
                    continue
                bury(provider, e.id)
                removed.add(e.id)
                notes.append(f"{provider} '{e.label}' (id {e.id}): login repetido da mesma conta, removido; fica '{keep.label}'")
        for e in rows:
            if e.id in revoked and e.id not in removed:
                problems.append(f"{provider} '{e.label}' teve o token revogado pelo provedor")
    return notes, problems


def message(problems: list[str]) -> str:
    where = "Windows" if os.name == "nt" else os.uname().nodename
    return (f"Hermes ({where}): conta(s) de modelo precisam de login de novo\n- "
            + "\n- ".join(problems)
            + "\nComo resolver: peca ao Hermes \"refaz o login da conta NOME\" (ou, num terminal, "
              "hermes auth remove PROVEDOR NOME e depois hermes auth add PROVEDOR --type oauth --label NOME)")


def forward(msg: str, cfg_path: Path) -> None:
    if not cfg_path.is_file():
        return
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    host = cfg.get("forward_ssh")
    if not host:
        return
    cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=20"]
    if cfg.get("ssh_key"):
        cmd += ["-i", os.path.expanduser(cfg["ssh_key"])]
    cmd += [host, "bash -lc 'hermes send -q -t telegram -f -'"]
    r = subprocess.run(cmd, input=msg, text=True, capture_output=True, timeout=90, creationflags=NO_WINDOW)
    if r.returncode:
        print(f"(repasse por ssh falhou: {r.stderr.strip()[-200:]})")


def install(deliver: str, schedule: str) -> int:
    dest = hermes_home() / "scripts" / "oauth_keepalive.py"
    dest.parent.mkdir(parents=True, exist_ok=True)
    if Path(__file__).resolve() != dest.resolve():
        shutil.copyfile(__file__, dest)
    hermes = shutil.which("hermes")
    if not hermes:
        print(f"copiado para {dest}; comando hermes nao encontrado, crie o cron manualmente")
        return 1
    listing = subprocess.run([hermes, "cron", "list"], capture_output=True, text=True, creationflags=NO_WINDOW).stdout
    if "oauth-keepalive" in listing:
        print(f"script atualizado em {dest}; o cron oauth-keepalive ja existe")
        return 0
    r = subprocess.run([hermes, "cron", "create", schedule, "--name", "oauth-keepalive", "--no-agent",
                        "--script", "oauth_keepalive.py", "--deliver", deliver],
                       capture_output=True, text=True, creationflags=NO_WINDOW)
    print(r.stdout.strip() or r.stderr.strip())
    return r.returncode


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Renova as contas OAuth do Hermes e avisa quando uma morre.")
    ap.add_argument("--install", action="store_true", help="copia para HERMES_HOME/scripts e cria o cron diario")
    ap.add_argument("--deliver", default="local", help="destino do aviso no cron (ex.: telegram, all). Padrao: local")
    ap.add_argument("--at", default="10 4 * * *", help="horario cron. Padrao: 04:10 todo dia")
    ap.add_argument("--within", type=float, default=0,
                    help="so renova contas que vencem em ate N minutos (0 = renova todas). "
                         "Use com o cron de hora em hora quando duas maquinas dividem as contas")
    args = ap.parse_args(argv)
    cfg_path = Path(__file__).with_suffix(".json")
    try:
        cfg = json.loads(cfg_path.read_text(encoding="utf-8")) if cfg_path.is_file() else {}
    except ValueError:
        cfg = {}
    if args.install and args.within:
        cfg["within"] = args.within  # o cron nao passa argumentos: guarda no .json ao lado
        cfg_path = hermes_home() / "scripts" / "oauth_keepalive.json"
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    if args.install:
        return install(args.deliver, args.at)
    notes, problems = maintain()
    problems += check(within=args.within or float(cfg.get("within") or 0))
    if notes:
        print("Hermes: manutencao das contas de modelo\n- " + "\n- ".join(notes))
    if problems and not already_alerted(problems):
        msg = message(problems)
        print(msg)
        forward(msg, Path(__file__).with_suffix(".json"))
    return 0


def already_alerted(problems: list[str], every: float = 86400) -> bool:
    """O mesmo aviso no maximo uma vez por dia: o cron roda de hora em hora e conta morta
    continua morta ate alguem refazer o login. Aviso novo (outra conta) sai na hora."""
    path = hermes_home() / "state" / "oauth-keepalive.json"
    key = "|".join(sorted(problems))
    try:
        last = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        last = {}
    if last.get("key") == key and time.time() - float(last.get("at") or 0) < every:
        return True
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"key": key, "at": time.time()}), encoding="utf-8")
    return False


if __name__ == "__main__":
    sys.exit(main())
