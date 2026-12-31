"""F209: the web server in front of AXAR keeps no till token and no search in its log, and no log grows for ever.

What Caddy really writes is checked with Caddy itself in deploy/selfhost/smoke.sh (CI job "selfhost"); here is
what can be checked without Docker: that both ways to reach AXAR use that one configuration."""
import re
from pathlib import Path

HERE = Path(__file__).resolve().parents[1] / "deploy" / "selfhost"


def services() -> dict[str, str]:
    text = (HERE / "compose.yaml").read_text(encoding="utf-8").split("\nservices:\n")[1].split("\nvolumes:\n")[0]
    parts = re.split(r"(?m)^  ([a-z-]+):\n", text)
    return dict(zip(parts[1::2], parts[2::2], strict=True))


def test_every_caddy_runs_the_configuration_that_cleans_its_log():
    caddies = {name: s for name, s in services().items() if "image: caddy" in s}
    assert set(caddies) == {"caddy", "caddy-lan"}
    for name, s in caddies.items():
        assert "- ./Caddyfile:/etc/caddy/Caddyfile:ro" in s, name
        assert "exec caddy run --config /etc/caddy/Caddyfile" in s, name
    log = (HERE / "Caddyfile").read_text(encoding="utf-8").split("log default {")[1].split("\n\t}\n")[0]
    assert "request>headers delete" in log and r'request>uri regexp "\?.*" ""' in log


def test_no_containers_log_grows_without_a_limit():
    text = (HERE / "compose.yaml").read_text(encoding="utf-8")
    assert re.search(r"x-logging: &logging\n  driver: json-file\n  options: \{max-size: \d+m, max-file: \"\d+\"\}", text)
    assert len(services()) >= 5
    for name, s in services().items():
        assert "    logging: *logging\n" in s, name
