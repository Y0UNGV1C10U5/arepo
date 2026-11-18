"""The no-AI jobs find the record when Hermes has FOLDED its long path onto two lines in config.yaml.

Found live on 18 November 2026: the Python the scheduler runs the jobs with has no YAML reader, so `case_db` falls back to
reading the lines itself. Hermes rewrote the settings with the path (it has spaces and a long dash) folded after the dash, a
space left at the end of the first line. The fallback read only the first line: clock alarms, the nightly check and backup and
the Inbox watch all stopped with "there's no case database at <half the path>". Made-up paths only."""
import importlib.util
import os

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("clock_alarms_folded", os.path.join(HERE, "..", "hermes", "jobs", "clock_alarms.py"))
alarms = importlib.util.module_from_spec(spec)
spec.loader.exec_module(alarms)

PATH = "/made/up/Made Up v Nobody — 00XX000/MADEUP_AREPO_S9_20260101T000000Z.db"
HEAD = "model:\n  default: made-up\nmcp_servers:\n  arepo:\n    command: python\n    args:\n    - -m\n    - arepo.plug\n    - --db\n"
TAIL = "    env:\n      A: '1'\nterminal:\n  backend: docker\n  docker_env:\n    AREPO_DB: /somewhere/else.db\n"
i = PATH.index("— ") + 1
LAYOUTS = {
    "one line": f"    - {PATH}\n",
    "folded, the space left at the line's end (as Hermes writes it)": f"    - {PATH[:i]} \n      {PATH[i + 1:]}\n",
    "folded, no space at the line's end": f"    - {PATH[:i]}\n      {PATH[i + 1:]}\n",
    "folded onto three lines": f"    - /made/up/Made Up v \n      Nobody — \n      00XX000/MADEUP_AREPO_S9_20260101T000000Z.db\n",
    "one line, quoted": f"    - '{PATH}'\n",
    "folded, quoted": f"    - \"{PATH[:i]}\n      {PATH[i + 1:]}\"\n",
}


@pytest.fixture(autouse=True)
def no_env(monkeypatch):
    monkeypatch.delenv("AREPO_DB", raising=False)


@pytest.mark.parametrize("layout", list(LAYOUTS))
def test_with_no_yaml_reader_the_whole_path_is_found(tmp_path, monkeypatch, layout):
    (tmp_path / "config.yaml").write_text(HEAD + LAYOUTS[layout] + TAIL, encoding="utf-8")
    monkeypatch.setattr(alarms, "_yaml", lambda text: None)          # the scheduler's Python: no YAML reader
    assert alarms.case_db(tmp_path) == PATH


@pytest.mark.parametrize("layout", list(LAYOUTS))
def test_the_fallback_agrees_with_a_real_yaml_reader(tmp_path, monkeypatch, layout):
    yaml = pytest.importorskip("yaml")
    text = HEAD + LAYOUTS[layout] + TAIL
    (tmp_path / "config.yaml").write_text(text, encoding="utf-8")
    assert yaml.safe_load(text)["mcp_servers"]["arepo"]["args"][-1] == PATH      # the layouts are honest YAML for that path
    assert alarms.case_db(tmp_path) == PATH
    monkeypatch.setattr(alarms, "_yaml", lambda text: None)
    assert alarms.case_db(tmp_path) == PATH


def test_the_next_setting_is_not_swallowed(tmp_path, monkeypatch):
    """What follows the path (another list item, or a key at the list's own depth or shallower) is not part of it."""
    text = HEAD + f"    - {PATH[:i]} \n      {PATH[i + 1:]}\n    - --other\n    - value\n" + TAIL
    (tmp_path / "config.yaml").write_text(text, encoding="utf-8")
    monkeypatch.setattr(alarms, "_yaml", lambda text: None)
    assert alarms.case_db(tmp_path) == PATH


def test_half_a_path_is_never_handed_back(tmp_path, monkeypatch):
    """If the lines can't be read as a path at all, the job says so; it does not go looking for a file that can't exist."""
    (tmp_path / "config.yaml").write_text("mcp_servers:\n  arepo:\n    args: [plug]\n", encoding="utf-8")
    monkeypatch.setattr(alarms, "_yaml", lambda text: None)
    with pytest.raises(SystemExit) as e:
        alarms.case_db(tmp_path)
    assert "can't find the case database" in str(e.value)
