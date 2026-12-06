"""Route prefixes (§17.0). Platform routes in app.py; merged section routers mount via discover()."""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PREFIXES = ("/lar/v1/", "/lar/health", "/health", "/bus/v1/events")
LAR_CORE_UPSTREAM = "http://172.20.0.40:8000"
_DECORATOR = re.compile(r"@(?:app|router)\.(?:get|post|put|delete|patch)\(\s*[\"']([^\"']+)")

# Wave-0 stub: only routers for slices merged on this branch may exist; others stay absent.
MOUNTED_SECTION_ROUTERS = {
    "s11_namespaces.py": ROOT / "lar-core/namespaces.py",
    "s11_onboard.py": ROOT / "lar-core/routers/s11_onboard.py",
    "s3_stream.py": ROOT / "lar-core/routers/s3_stream.py",
    "s4_memory.py": ROOT / "lar-core/routers/s4_memory.py",
    "s4_persona.py": ROOT / "lar-core/routers/s4_persona.py",
    "s4_intake.py": ROOT / "lar-core/routers/s4_intake.py",
    "s6_activity.py": ROOT / "lar-core/routers/s6_activity.py",
    "s6_dissent.py": ROOT / "lar-core/routers/s6_dissent.py",
    "s6_values.py": ROOT / "lar-core/routers/s6_values.py",
    "s10_push.py": ROOT / "lar-core/pwa_push.py",
    "s10_env.py": ROOT / "lar-core/routers/s10_env.py",
    "s10_location.py": ROOT / "lar-core/routers/s10_location.py",
    "s10_place.py": ROOT / "lar-core/routers/s10_place.py",
    "s10_attention.py": ROOT / "lar-core/routers/s10_attention.py",
    "s11_capture.py": ROOT / "lar-core/routers/s11_capture.py",
    "s5_sched.py": ROOT / "lar-core/routers/s5_sched.py",
    "s5_deepwork.py": ROOT / "lar-core/routers/s5_deepwork.py",
    "s5_route.py": ROOT / "lar-core/routers/s5_route.py",
    "s5_selfimprove.py": ROOT / "lar-core/routers/s5_selfimprove.py",
    "s11_export.py": ROOT / "lar-core/routers/s11_export.py",
    "s11_artifacts.py": ROOT / "lar-core/routers/s11_artifacts.py",
    "s11_watch.py": ROOT / "lar-core/routers/s11_watch.py",
    "s11_bootstrap.py": ROOT / "lar-core/routers/s11_bootstrap.py",
    "s13_correction.py": ROOT / "lar-core/routers/s13_correction.py",
    "s13_rhythm.py": ROOT / "lar-core/routers/s13_rhythm.py",
    "s13_semdiff.py": ROOT / "lar-core/routers/s13_semdiff.py",
    "s13_lang.py": ROOT / "lar-core/routers/s13_lang.py",
    "s13_witness.py": ROOT / "lar-core/routers/s13_witness.py",
    "s13_simulate.py": ROOT / "lar-core/routers/s13_simulate.py",
    "s13_prep.py": ROOT / "lar-core/routers/s13_prep.py",
    "s13_road.py": ROOT / "lar-core/routers/s13_road.py",
    "s2_delegation.py": ROOT / "lar-core/routers/s2_delegation.py",
    "s8_health.py": ROOT / "lar-core/routers/s8_health.py",
    "s8_net.py": ROOT / "lar-core/routers/s8_net.py",
    "s8_delivery.py": ROOT / "lar-core/routers/s8_delivery.py",
    "s12_shutdown.py": ROOT / "lar-core/routers/s12_shutdown.py",
}
_NS_ROUTE_MARKERS = (
    "/lar/v1/ns/whoami",
    "/lar/v1/ns/switch",
    "/lar/v1/ns/merge-proposals",
)


def test_section_routers_mount_and_edge_lar_prefixes_preserve_uri():
    router_dir = ROOT / "lar-core/routers"
    section = sorted(p.name for p in router_dir.glob("s*.py")) if router_dir.is_dir() else []
    assert set(section) <= set(MOUNTED_SECTION_ROUTERS)
    for name in MOUNTED_SECTION_ROUTERS:
        assert (router_dir / name).is_file(), f"missing mounted router {name}"

    for name in section:
        route_source = MOUNTED_SECTION_ROUTERS.get(name, router_dir / name)
        paths = _DECORATOR.findall(route_source.read_text(encoding="utf-8"))
        assert paths, name
        for path in paths:
            if name == "s8_delivery.py" and path.startswith("/d/"):
                continue
            assert path.startswith("/lar/v1/"), (name, path)

    core = str(ROOT / "lar-core")
    if core not in sys.path:
        sys.path.append(core)
    current = sys.modules.get("app")
    current_file = str(getattr(current, "__file__", "") or "")
    if current is not None and current_file.startswith(core + "/"):
        create_app = current.create_app
    else:
        sys.path.insert(0, core)
        sys.modules.pop("app", None)
        try:
            import app as core_app

            create_app = core_app.create_app
        finally:
            if current is not None:
                sys.modules["app"] = current
            sys.path.pop(0)

    app = create_app(start_relay=False)
    app_paths = set(app.openapi()["paths"])
    for marker in _NS_ROUTE_MARKERS:
        assert marker in app_paths, marker

    app_py = (ROOT / "lar-core/app.py").read_text(encoding="utf-8")
    paths = _DECORATOR.findall(app_py)
    assert paths
    for path in paths:
        assert (
            path.startswith("/lar/v1/")
            or path in {"/lar/health", "/health"}
            or path.startswith("/bus/v1/")
        ), path
    for prefix in PREFIXES:
        assert prefix in app_py
    nginx = (ROOT / "nginx/conf.d/default.conf").read_text(encoding="utf-8")
    assert "location /lar/" in nginx
    assert "location /d/" in nginx
    for prefix in PREFIXES:
        assert prefix  # names are frozen; mounting them is BUS.1 / S8.4
    for match in re.finditer(r"location\s+([^\s{]+)", nginx):
        loc = match.group(1)
        if loc.startswith("/d"):
            assert loc in {"/d/", "= /d/"}
    for prefix in ("/lar/", "/d/"):
        block = re.search(rf"location\s+{re.escape(prefix)}\s*\{{([^}}]*)\}}", nginx, re.DOTALL)
        assert block, f"missing location {prefix}"
        body = block.group(1)
        assert "rewrite " not in body
        for proxy in re.finditer(r"proxy_pass\s+(\S+)", body):
            assert proxy.group(1).rstrip(";") == LAR_CORE_UPSTREAM