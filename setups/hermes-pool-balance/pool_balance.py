"""Reordena as contas do pool do Hermes para gastar primeiro a cota que vai vencer.

Por que existe: com a estrategia fill_first o Hermes usa a conta #1 ate ela
esgotar. Cota semanal que reseta sem uso e cota perdida. Este script le o uso
REAL de cada conta (API de uso do provedor), calcula quanto de cota sobra por
hora ate o reset semanal e coloca na frente a conta que mais perde se ficar
parada. Cada chat novo (CLI, desktop, Telegram, cron) le o pool do disco ao
nascer e comeca na conta da frente; conversas abertas seguem na conta delas, sem
perder o cache de prompt.

Regras (em ordem):
  1. Conta morta, desativada, em cooldown local, travada pelo provedor, com a
     janela de 5 h >= 85 % ou a semanal >= 95 % vai para o fim (ordem: a que
     libera antes fica antes).
  2. As demais: maior urgencia = (100 - uso semanal %) / horas ate o reset semanal.
  3. Histerese: a conta que ja esta na frente fica la enquanto a urgencia dela
     for >= 85 % da melhor, para nao alternar a cada rodada por diferenca minima.
  Conta cujo uso nao deu para ler mantem a posicao relativa.

Uso:
  python pool_balance.py              mede e reordena (modo cron, silencioso)
  python pool_balance.py --dry-run    so mostra a decisao
  python pool_balance.py --install [--every 10m]   copia para HERMES_HOME/scripts e cria o cron

Nao renova token nenhum (quem renova e o oauth-keepalive / hermes-link): so usa
o access token atual. Estado da ultima decisao: HERMES_HOME/state/pool-balance.json.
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
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

PROVIDERS = ("anthropic", "openai-codex")
FIVE_HOUR_BLOCK = 85.0
WEEK_BLOCK = 95.0
HYSTERESIS = 0.85
WEEK_H = 168.0
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def hermes_home() -> Path:
    env = os.environ.get("HERMES_HOME", "").strip()
    if env:
        return Path(env)
    local = os.environ.get("LOCALAPPDATA", "").strip()
    if os.name == "nt" and local:
        return Path(local) / "hermes"
    return Path.home() / ".hermes"


def _ts(value) -> float | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _get(url: str, headers: dict) -> dict:
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=12) as r:
        return json.load(r)


def read_usage(provider: str, token: str) -> dict:
    """Normaliza para {five, five_reset, week, week_reset, locked} (percentuais e epoch)."""
    if provider == "anthropic":
        d = _get("https://api.anthropic.com/api/oauth/usage", {
            "Authorization": f"Bearer {token}", "anthropic-beta": "oauth-2025-04-20",
            "User-Agent": "claude-cli/2.0.0"})
        f, w = d.get("five_hour") or {}, d.get("seven_day") or {}
        return {"five": float(f.get("utilization") or 0), "five_reset": _ts(f.get("resets_at")),
                "week": float(w.get("utilization") or 0), "week_reset": _ts(w.get("resets_at")),
                "locked": bool(f.get("locked_reason") or w.get("locked_reason"))}
    d = _get("https://chatgpt.com/backend-api/wham/usage", {
        "Authorization": f"Bearer {token}", "User-Agent": "codex_cli_rs/0.40.0"})
    out = {"five": 0.0, "five_reset": None, "week": 0.0, "week_reset": None, "locked": False}
    rl = d.get("rate_limit") or {}
    for win in (rl.get("primary_window"), rl.get("secondary_window")):
        if not win:
            continue
        # A janela nao vem rotulada: 18000 s = 5 h, 604800 s = semana.
        key = "week" if int(win.get("limit_window_seconds") or 0) >= 86400 else "five"
        out[key] = float(win.get("used_percent") or 0)
        reset = win.get("reset_at") or (time.time() + float(win["reset_after_seconds"])
                                         if win.get("reset_after_seconds") is not None else None)
        out[key + "_reset"] = float(reset) if reset else None
    out["locked"] = rl.get("allowed") is False or bool(rl.get("limit_reached"))
    return out


def rank(rows: list[dict], now: float) -> list[dict]:
    """rows: {id, label, priority, blocked_until (epoch|None), usage (dict|None)}. Devolve a nova ordem."""
    for r in rows:
        u, until = r.get("usage"), r.get("blocked_until")
        r["urgency"] = None
        if u is None:
            continue
        if u["locked"] or u["five"] >= FIVE_HOUR_BLOCK or u["week"] >= WEEK_BLOCK:
            frees = [u["week_reset"] if u["week"] >= WEEK_BLOCK or u["locked"] else None,
                     u["five_reset"] if u["five"] >= FIVE_HOUR_BLOCK or u["locked"] else None]
            until = max([t for t in frees + [until] if t] or [now + WEEK_H * 3600])
            r["blocked_until"] = until
        if not until or until <= now:
            hours = max(((u["week_reset"] or now + WEEK_H * 3600) - now) / 3600, 0.25)
            r["urgency"] = (100.0 - u["week"]) / hours
    by_prio = sorted(rows, key=lambda r: r["priority"])
    free = [r for r in by_prio if r["urgency"] is not None]
    unknown = [r for r in by_prio if r["urgency"] is None and not ((r.get("blocked_until") or 0) > now)]
    blocked = sorted((r for r in by_prio if r["urgency"] is None and (r.get("blocked_until") or 0) > now),
                     key=lambda r: r["blocked_until"])
    free.sort(key=lambda r: (-r["urgency"], r["usage"]["five"]))
    head = by_prio[0] if by_prio else None
    if free and head is not None and head in free and head is not free[0] \
            and head["urgency"] >= HYSTERESIS * free[0]["urgency"]:
        free.remove(head)
        free.insert(0, head)
    # Conta sem leitura de uso fica onde estava em relacao as livres (nao sobe nem cai por falta de dado).
    order = free[:]
    for r in unknown:
        pos = sum(1 for x in by_prio[:by_prio.index(r)] if x in order)
        order.insert(pos, r)
    return order + blocked


def _blocked_until(entry, dead: str, exhausted: str) -> float | None:
    extra = getattr(entry, "extra", None) or {}
    if entry.last_status == dead or extra.get("disabled"):
        return float("inf")
    if entry.last_status == exhausted:
        reset = getattr(entry, "last_error_reset_at", None)
        return float(reset) if reset else (entry.last_status_at or 0) + 3600
    return None


def _token_alive(entry) -> bool:
    tok = entry.access_token or ""
    ms = int(getattr(entry, "expires_at_ms", 0) or 0)
    if tok.count(".") == 2:
        try:
            body = tok.split(".")[1]
            ms = max(ms, int(json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))).get("exp") or 0) * 1000)
        except (ValueError, TypeError):
            pass
    return bool(tok) and (not ms or ms / 1000 > time.time() + 60)


def balance(dry_run: bool = False) -> dict:
    os.environ.setdefault("HERMES_DISABLE_LAZY_INSTALLS", "1")
    sys.path.insert(0, os.environ.get("HERMES_AGENT_DIR", "").strip() or str(hermes_home() / "hermes-agent"))
    from agent.credential_pool import STATUS_DEAD, STATUS_EXHAUSTED, load_pool

    now, report = time.time(), {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "providers": {}}
    for provider in PROVIDERS:
        try:
            pool = load_pool(provider)
            entries = list(pool.entries())
        except Exception as exc:
            report["providers"][provider] = {"error": type(exc).__name__}
            continue
        if len(entries) < 2:
            continue
        rows = [{"id": e.id, "label": e.label, "priority": e.priority,
                 "blocked_until": _blocked_until(e, STATUS_DEAD, STATUS_EXHAUSTED), "entry": e} for e in entries]

        def fetch(r):
            e = r["entry"]
            if e.auth_type != "oauth" or r["blocked_until"] == float("inf") or not _token_alive(e):
                return None
            try:
                return read_usage(provider, e.access_token)
            except Exception:
                return None

        with ThreadPoolExecutor(max_workers=len(rows)) as ex:
            for r, u in zip(rows, ex.map(fetch, rows)):
                r["usage"] = u
        before = [r["id"] for r in sorted(rows, key=lambda r: r["priority"])]
        order = rank(rows, now)
        after = [r["id"] for r in order]
        changed = after != before
        if changed and not dry_run:
            for idx, cid in enumerate(after):
                pool.move_entry(cid, idx)
        report["providers"][provider] = {
            "changed": changed, "applied": changed and not dry_run,
            "order": [{"label": r["label"],
                       "urgency_pct_per_h": round(r["urgency"], 2) if r["urgency"] is not None else None,
                       "five_pct": (r["usage"] or {}).get("five"), "week_pct": (r["usage"] or {}).get("week"),
                       "week_reset": (datetime.fromtimestamp(r["usage"]["week_reset"], timezone.utc)
                                      .isoformat(timespec="minutes") if r["usage"] and r["usage"]["week_reset"] else None),
                       "blocked": bool(r.get("blocked_until") and r["blocked_until"] > now)} for r in order],
        }
    if not dry_run:
        state = hermes_home() / "state" / "pool-balance.json"
        state.parent.mkdir(parents=True, exist_ok=True)
        state.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return report


def install(every: str) -> int:
    dest = hermes_home() / "scripts" / "pool_balance.py"
    dest.parent.mkdir(parents=True, exist_ok=True)
    if Path(__file__).resolve() != dest.resolve():
        shutil.copyfile(__file__, dest)
    hermes = shutil.which("hermes")
    if not hermes:
        print(f"copiado para {dest}; comando hermes nao encontrado, crie o cron manualmente")
        return 1
    listing = subprocess.run([hermes, "cron", "list"], capture_output=True, text=True, creationflags=NO_WINDOW).stdout
    if "pool-balance" in listing:
        print(f"script atualizado em {dest}; o cron pool-balance ja existe")
        return 0
    r = subprocess.run([hermes, "cron", "create", f"every {every}", "--name", "pool-balance", "--no-agent",
                        "--script", "pool_balance.py", "--deliver", "local"],
                       capture_output=True, text=True, creationflags=NO_WINDOW)
    print(r.stdout.strip() or r.stderr.strip())
    return r.returncode


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Coloca na frente do pool a conta cuja cota vence antes sem uso.")
    ap.add_argument("--dry-run", action="store_true", help="so mostra a decisao, nao grava")
    ap.add_argument("--install", action="store_true", help="copia para HERMES_HOME/scripts e cria o cron")
    ap.add_argument("--every", default="10m", help="intervalo do cron. Padrao: 10m")
    args = ap.parse_args(argv)
    if args.install:
        return install(args.every)
    report = balance(dry_run=args.dry_run)
    if args.dry_run:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0  # modo cron: silencioso; o estado fica em state/pool-balance.json


if __name__ == "__main__":
    sys.exit(main())
