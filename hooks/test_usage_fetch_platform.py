import importlib.util
import tempfile
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "usage_fetch", Path(__file__).with_name("usage-fetch.py")
)
assert spec and spec.loader
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def test_non_mac_exits_without_touching_the_synced_cache():
    with tempfile.TemporaryDirectory() as tmp:
        cache = Path(tmp) / "cache.json"
        cache.write_text('{"orgs": [{"label": "rc-inc"}]}')
        mod.CACHE_FILE = str(cache)
        mod.sys.platform = "linux"
        try:
            mod.main()
        except SystemExit as e:
            assert e.code == 0
        assert cache.read_text() == '{"orgs": [{"label": "rc-inc"}]}'
