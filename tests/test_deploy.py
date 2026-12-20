"""Deployment invariants: dashboards and alerts use real metrics; compose stays paper-only and private."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from signal_bot.observability import metrics

ROOT = Path(__file__).resolve().parent.parent
DASHBOARDS = sorted((ROOT / "deploy/grafana/dashboards").glob("*.json"))
ALERTS = ROOT / "deploy/prometheus/alerts.yml"
COMPOSE = ROOT / "docker-compose.yml"
# Metrics from other exporters (node-exporter textfile written by deploy/backup/backup.sh).
EXTERNAL = {"signalbot_backup_last_success_timestamp_seconds", "signalbot_backup_last_size_bytes"}


def _exported_names() -> set[str]:
    names = set()
    for metric in metrics.REGISTRY.collect():
        for sample in metric.samples:
            names.add(sample.name)
        names.add(metric.name)
    return names


def _referenced(text: str) -> set[str]:
    return set(re.findall(r"\bsignalbot_[a-z0-9_]+", text))


def test_every_dashboard_and_alert_metric_is_exported_by_the_bot():
    exported = _exported_names()
    texts = [p.read_text() for p in DASHBOARDS] + [ALERTS.read_text()]
    missing = {n for t in texts for n in _referenced(t)} - exported - EXTERNAL
    # Labelled metrics with no children yet export no samples: check the family names too.
    families = {m.name for m in metrics.REGISTRY.collect()}
    missing = {n for n in missing if not any(n == f or n.startswith(f + "_") for f in families)}
    assert not missing, (
        f"dashboards/alerts reference metrics the bot does not export: {sorted(missing)}"
    )


def test_backup_metric_names_match_the_backup_script():
    script = (ROOT / "deploy/backup/backup.sh").read_text()
    assert EXTERNAL <= _referenced(script)


def test_dashboards_are_valid_and_use_provisioned_datasources():
    provisioned = yaml.safe_load(
        (ROOT / "deploy/grafana/provisioning/datasources/datasources.yml").read_text()
    )
    uids = {d["uid"] for d in provisioned["datasources"]}
    for path in DASHBOARDS:
        dash = json.loads(path.read_text())
        assert dash["uid"] and dash["title"]
        ids = [p["id"] for p in dash["panels"]]
        assert len(ids) == len(set(ids)), f"duplicate panel ids in {path.name}"
        # A datasource picked by a selector (e.g. "${tradedb}") must offer only
        # provisioned datasources of its type.
        ds_vars = {}
        for var in dash.get("templating", {}).get("list", []):
            if var.get("type") == "datasource":
                pattern = re.compile(var["regex"].strip("/"))
                choices = {
                    d["uid"]
                    for d in provisioned["datasources"]
                    if d["type"] == var["query"] and pattern.search(d["name"])
                }
                assert choices, f"{path.name}: selector ${var['name']} matches no datasource"
                ds_vars["${" + var["name"] + "}"] = choices
        for panel in dash["panels"]:
            for target in panel.get("targets", []):
                uid = (target.get("datasource") or panel.get("datasource") or {}).get("uid")
                assert uid in uids or uid in ds_vars, (
                    f"{path.name}: panel {panel['title']!r} uses unknown datasource {uid}"
                )


def test_dashboards_filter_every_bot_metric_to_the_selected_bot():
    """Two paper bots run side by side: no panel may add up both bots' numbers."""
    for path in DASHBOARDS:
        dash = json.loads(path.read_text())
        assert any(v["name"] == "bot" for v in dash["templating"]["list"]), path.name
        for panel in dash["panels"]:
            for target in panel.get("targets", []):
                expr = target.get("expr", "")
                for m in re.finditer(
                    r"\b((?:signalbot|process)_[a-z0-9_]+)(\{[^}]*\}[^{]*)?", expr
                ):
                    if m.group(1).startswith("signalbot_backup_") or "service=" in expr:
                        continue
                    assert re.match(
                        r"\b(?:signalbot|process)_[a-z0-9_]+\{[^{]*instance=\"\$\{bot\}:8080\"",
                        expr[m.start() :],
                    ), f"{path.name}: {panel['title']!r} reads {m.group(1)} for every bot"


def test_second_paper_bot_is_optional_paper_only_and_separate():
    compose = yaml.safe_load(COMPOSE.read_text())
    services = compose["services"]
    tp, main = services["bot-tp"], services["bot"]
    env = tp["environment"]
    assert tp["profiles"] == ["tp"]  # never started by a plain `docker compose up`
    assert env["EXEC_MODE"] == "paper" and env["PAPER_ONLY"] == "true"
    # since Dec 2026: the third bot's strategy at 1% with idea-H sizing, on a fresh $5,000
    assert env["STRATEGY_CONFIG"].endswith("trend_portfolio_tp15_pause_h.toml")
    assert env["PAPER_INITIAL_EQUITY"] == "5000"
    # its own operator cap covers the largest soft-sized trade (1% x 1.5) and no more
    assert env["RISK_PCT_PER_TRADE"] == "1.5"
    assert env["DATABASE_URL"].endswith("/signal_bot_tp")
    assert main["environment"]["DATABASE_URL"].endswith("/signal_bot")
    assert env["TELEGRAM_COMMANDS"] == "false" and env["BOT_LABEL"]
    assert tp["volumes"] != main["volumes"] and "botdata-tp" in compose["volumes"]
    assert tp["ports"] == ["127.0.0.1:8081:8080"]
    assert tp["image"] == main["image"]
    roles = (ROOT / "deploy/postgres/roles.sh").read_text()
    assert "for db in signal_bot_tp signal_bot_tp2" in roles and "CREATE DATABASE %I" in roles
    assert "signal_bot_tp" in (ROOT / "deploy/backup/backup.sh").read_text()
    prom = (ROOT / "deploy/prometheus/prometheus.yml").read_text()
    assert '"bot-tp"' in prom and "regex: (bot-tp2?|bot-bn|bot-live)" in prom


def test_second_bot_reset_saves_the_old_history_before_emptying_the_slot():
    script = (ROOT / "deploy/reset-paper-tp.sh").read_text()
    # needs an explicit go-ahead, and checks the checkout before touching anything
    assert '"${2:-}" != "--delete-old-history"' in script
    assert script.index("preflight") < script.index("stop bot-tp")
    assert "trend_portfolio_tp15_pause_h.toml" in script
    # the dump and the paper checkpoint are saved before the database is dropped
    dump = script.index("pg_dump -Fc -U signalbot -d signal_bot_tp")
    state = script.index('cat "$PAPER_STATE_PATH"')
    drop = script.index("DROP DATABASE IF EXISTS signal_bot_tp WITH (FORCE)")
    assert dump < drop and state < drop and 'test -s "$snapshot/signal_bot_tp.dump"' in script
    # only bot-tp's database and checkpoint are touched; the slot is verified empty
    assert script.count("DROP DATABASE") == 1 and "signal_bot_tp2" not in script
    assert "run --rm --no-deps -T db-roles" in script and '[ "$tables" = 0 ]' in script
    assert "set -euo pipefail" in script


def test_binance_demo_bot_is_optional_pinned_to_demo_and_separate():
    compose = yaml.safe_load(COMPOSE.read_text())
    services = compose["services"]
    bn, main = services["bot-bn"], services["bot"]
    env = bn["environment"]
    assert bn["profiles"] == ["bn"]  # never started by a plain `docker compose up`
    # demo trading is pinned in compose, not taken from .env; production stays refused
    assert env["EXEC_VENUE"] == "binance" and env["BINANCE_TRADE_MODE"] == "demo"
    assert env["EXEC_MODE"] == "live" and env["LIVE_TRADING_ACKNOWLEDGED"] == "false"
    assert env["STRATEGY_CONFIG"].endswith("trend_portfolio_1pct.toml")
    assert env["DATABASE_URL"].endswith("/signal_bot_bn")
    assert env["TELEGRAM_COMMANDS"] == "false" and env["BOT_LABEL"]
    assert bn["volumes"] != main["volumes"] and "botdata-bn" in compose["volumes"]
    assert bn["ports"] == ["127.0.0.1:8083:8080"] and bn["image"] == main["image"]
    assert "signal_bot_bn" in (ROOT / "deploy/postgres/roles.sh").read_text()
    assert "tp tp2 bn" in (ROOT / "deploy/backup/backup.sh").read_text()
    assert '"bot-bn"' in (ROOT / "deploy/prometheus/prometheus.yml").read_text()
    assert "bn:bot-bn" in (ROOT / "deploy/update.sh").read_text()
    # visible in Grafana (bot selector, trade database, logs) and tagged in alerts
    sources = (ROOT / "deploy/grafana/provisioning/datasources/datasources.yml").read_text()
    assert "database: signal_bot_bn" in sources
    for board in ("signal-bot.json", "signal-bot-overview.json"):
        assert ": bot-bn" in (ROOT / "deploy/grafana/dashboards" / board).read_text(), board
    assert "bot-tp2|bot-bn" in (ROOT / "deploy/alloy/config.alloy").read_text()
    assert '"bot-bn:8080"' in (ROOT / "deploy/alertmanager/telegram.tmpl").read_text()
    assert "signal_bot_bn-*)" in (ROOT / "deploy/restore.sh").read_text()


def test_third_paper_bot_copies_the_second_and_changes_only_its_account_rules():
    compose = yaml.safe_load(COMPOSE.read_text())
    services = compose["services"]
    tp2, tp = services["bot-tp2"], services["bot-tp"]
    env = tp2["environment"]
    assert tp2["profiles"] == ["tp2"]
    assert env["EXEC_MODE"] == "paper" and env["PAPER_ONLY"] == "true"
    assert env["STRATEGY_CONFIG"].endswith("trend_portfolio_tp15_pause.toml")
    assert env["DATABASE_URL"].endswith("/signal_bot_tp2")
    assert (
        env["TELEGRAM_COMMANDS"] == "false" and env["BOT_LABEL"] != tp["environment"]["BOT_LABEL"]
    )
    assert tp2["ports"] == ["127.0.0.1:8082:8080"] and "botdata-tp2" in compose["volumes"]
    assert tp2["image"] == tp["image"]
    # every port and volume is its own
    ports = [p for svc in services.values() for p in svc.get("ports", [])]
    assert len(ports) == len(set(ports))
    for path in ("deploy/postgres/roles.sh", "deploy/backup/backup.sh", "deploy/restore.sh"):
        assert "tp2" in (ROOT / path).read_text(), path
    assert "bot-tp2" in (ROOT / "deploy/grafana/dashboards/signal-bot-overview.json").read_text()
    fork = (ROOT / "deploy/fork-paper-tp2.sh").read_text()
    # copies the second bot's database and paper checkpoint into the empty third bot
    assert "pg_dump -Fc -U signalbot -d signal_bot_tp " in fork
    assert "-d signal_bot_tp2 <" in fork and "stop bot-tp" in fork
    assert "already contains tables" in fork and 'test ! -e "$PAPER_STATE_PATH"' in fork


def test_live_delta_bot_is_optional_needs_the_owners_go_ahead_and_is_separate():
    compose = yaml.safe_load(COMPOSE.read_text())
    services = compose["services"]
    live, main = services["bot-live"], services["bot"]
    env = live["environment"]
    assert live["profiles"] == ["live"]  # never started by a plain `docker compose up`
    # real orders on Delta India production, pinned here and not taken from the shared .env
    assert env["EXEC_MODE"] == "live" and env["EXEC_VENUE"] == "delta"
    assert env["DELTA_MODE"] == "production" and env["PAPER_ONLY"] == "false"
    # refused until the owner sets the go-ahead; it defaults to false
    assert env["LIVE_TRADING_ACKNOWLEDGED"] == "${DELTA_LIVE_ACKNOWLEDGED:-false}"
    # its own key names: no other bot reads them, and no other bot may trade live on Delta
    assert env["DELTA_API_KEY"] == "${DELTA_LIVE_API_KEY:-}"
    assert env["DELTA_API_SECRET"] == "${DELTA_LIVE_API_SECRET:-}"
    for name, svc in services.items():
        other = svc.get("environment") or {}
        if name != "bot-live" and isinstance(other, dict):
            assert "DELTA_LIVE" not in str(other), name
            assert not (other.get("EXEC_MODE") == "live" and other.get("EXEC_VENUE") != "binance")
    # Old H: idea H sizing on the third bot's strategy, with its 1.5% cap for the largest trade
    assert env["STRATEGY_CONFIG"].endswith("trend_portfolio_tp15_pause_h.toml")
    assert env["RISK_PCT_PER_TRADE"] == "1.5"
    # no entries before 1 Jan 2027 00:00 IST unless the owner changes it
    default = env["ENTRIES_NOT_BEFORE"].split(":-", 1)[1].rstrip("}")
    start = datetime.fromisoformat(default)
    assert start == datetime(2027, 1, 1, 0, 0, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    assert env["DATABASE_URL"].endswith("/signal_bot_live")
    assert env["TELEGRAM_COMMANDS"] == "false" and "LIVE" in env["BOT_LABEL"]
    assert live["volumes"] != main["volumes"] and "botdata-live" in compose["volumes"]
    assert live["ports"] == ["127.0.0.1:8084:8080"] and live["image"] == main["image"]
    assert "signal_bot_live" in (ROOT / "deploy/postgres/roles.sh").read_text()
    assert "tp tp2 bn live" in (ROOT / "deploy/backup/backup.sh").read_text()
    assert '"bot-live"' in (ROOT / "deploy/prometheus/prometheus.yml").read_text()
    assert "live:bot-live" in (ROOT / "deploy/update.sh").read_text()
    assert "signal_bot_live-*)" in (ROOT / "deploy/restore.sh").read_text()
    # the paper-deployment alarm exempts it; every other alert still covers it
    alerts = (ROOT / "deploy/prometheus/alerts.yml").read_text()
    assert 'instance!="bot-live:8080"' in alerts and alerts.count("bot-live") == 2
    sources = (ROOT / "deploy/grafana/provisioning/datasources/datasources.yml").read_text()
    assert "database: signal_bot_live" in sources
    for board in ("signal-bot.json", "signal-bot-overview.json"):
        assert ": bot-live" in (ROOT / "deploy/grafana/dashboards" / board).read_text(), board
    assert "bot-bn|bot-live" in (ROOT / "deploy/alloy/config.alloy").read_text()
    assert '"bot-live:8080"' in (ROOT / "deploy/alertmanager/telegram.tmpl").read_text()
    example = (ROOT / "deploy/paper.env.example").read_text()
    assert "#DELTA_LIVE_API_KEY=" in example and "#DELTA_LIVE_ACKNOWLEDGED=true" in example


def test_overview_dashboard_is_generated_from_its_source():
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "build_overview", ROOT / "deploy/grafana/build_overview.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    committed = json.loads(
        (ROOT / "deploy/grafana/dashboards/signal-bot-overview.json").read_text()
    )
    assert committed == json.loads(json.dumps(mod.build())), (
        "run: python deploy/grafana/build_overview.py"
    )


def test_open_risk_panels_show_the_entry_limit_next_to_actual_exposure():
    dash = json.loads((ROOT / "deploy/grafana/dashboards/signal-bot-overview.json").read_text())
    panel = next(p for p in dash["panels"] if p["title"].startswith("Open risk to stops"))
    exprs = [t["expr"] for t in panel["targets"]]
    assert 'signalbot_portfolio_open_risk_ratio{instance="${bot}:8080"}' in exprs
    assert 'signalbot_portfolio_limit{instance="${bot}:8080", limit="max_open_risk"}' in exprs
    assert "new entries only" in panel["description"]


def test_compose_is_paper_only_and_private():
    compose = yaml.safe_load(COMPOSE.read_text())
    services = compose["services"]
    bot = services["bot"]["environment"]
    assert bot["EXEC_MODE"] == "paper" and bot["PAPER_ONLY"] == "true"
    for name, svc in services.items():
        for port in svc.get("ports", []):
            assert str(port).startswith("127.0.0.1:"), f"{name} publishes {port} beyond localhost"
        if name not in ("db-roles",):
            assert svc.get("restart") == "unless-stopped", (
                f"{name} would not come back after a reboot"
            )
    named = set(compose["volumes"])
    assert {
        "pgdata",
        "botdata",
        "prometheus-data",
        "grafana-data",
        "loki-data",
        "alertmanager-data",
    } <= named
    assert services["grafana"]["environment"]["GF_AUTH_ANONYMOUS_ENABLED"] == "false"


def test_alertmanager_template_placeholders_are_all_rendered():
    tmpl = (ROOT / "deploy/alertmanager/alertmanager.yml.tmpl").read_text()
    entry = (ROOT / "deploy/alertmanager/entrypoint.sh").read_text()
    for placeholder in set(re.findall(r"__[A-Z_]+__", tmpl)):
        assert placeholder in entry, f"{placeholder} is never substituted"


def test_paper_only_setting_refuses_live():
    from signal_bot.config import Settings

    s = Settings(
        _env_file=None, exec_mode="live", paper_only=True, delta_api_key="k", delta_api_secret="s"
    )
    assert any("PAPER_ONLY" in p for p in s.validate_for_startup())


def test_renamed_datasources_are_deleted_before_provisioning():
    # Grafana looks a provisioned datasource up by name. Renaming one but keeping its uid
    # makes the create fail on the uid ("data source with the same uid already exists")
    # and Grafana stops at startup, so the old name must be listed under deleteDatasources.
    cfg = yaml.safe_load(
        (ROOT / "deploy/grafana/provisioning/datasources/datasources.yml").read_text()
    )
    current = {d["name"] for d in cfg["datasources"]}
    deleted = {d["name"] for d in cfg.get("deleteDatasources", [])}
    assert "Signal Bot DB (TP 1.5R)" in deleted
    assert not deleted & current, "a datasource that is still provisioned must not be deleted"
    uids = [d["uid"] for d in cfg["datasources"]]
    assert len(uids) == len(set(uids))


def test_update_script_points_the_default_image_tag_at_the_deployed_build():
    """Plain `docker compose up/run` uses signal-bot:local; it must not be an old build."""
    script = (ROOT / "deploy/update.sh").read_text()
    build = script.index("docker compose build bot")
    tag = script.index('docker tag "signal-bot:$SIGNAL_BOT_COMMIT" signal-bot:local')
    up = script.index("\ndocker compose up -d\n")
    assert build < tag < up
    compose = yaml.safe_load(COMPOSE.read_text())
    for name in ("bot", "bot-tp", "bot-tp2", "bot-bn", "bot-live"):
        assert compose["services"][name]["image"] == "signal-bot:${SIGNAL_BOT_COMMIT:-local}"


def test_update_script_profile_warning_cannot_fire_for_an_updated_bot():
    """`docker ... | grep -q` under pipefail fails when grep closes the pipe early."""
    script = (ROOT / "deploy/update.sh").read_text()
    assert "set -euo pipefail" in script
    assert "| grep -q" not in script
    assert "existing=$(docker compose ps --all --services" in script
    assert "enabled=$(docker compose config --services)" in script
    assert 'grep -qx "$service" <<<"$existing" && ! grep -qx "$service" <<<"$enabled"' in script
