# Abliteration Lens tests: where Hugging Face refuses a load (an expired sign-in is refused even for
# a public model) or cannot be reached, the copy on this machine is loaded. No network, no model.
# Run: .venv/bin/python -m pytest -q
# SPDX-License-Identifier: GPL-3.0-or-later
import sys
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from abliteration import model as mdl  # noqa: E402

MID, SNAP = "test/some-model", "/cache/snapshots/abc"
LOCAL = ("config", "snap", "float32", "tok", "float32", "model")


def expired():
    """As transformers raises it: its own OSError, with Hugging Face's answer as the cause."""
    e = OSError(f"{MID} is not a valid model identifier")
    e.__cause__ = requests.HTTPError('401 Client Error. OAuth token has expired: "exp" claim timestamp check failed')
    return e


def reader(monkeypatch, online, local=LOCAL, cached=True):
    """A session whose reads give `online` and `local` (raised where they are errors), and the list of its reads."""
    s, asked = mdl.Session(), []

    def read(model_id, revision, dtype, folder=None):
        asked.append(folder or "online")
        out = local if folder else online
        if isinstance(out, Exception):
            raise out
        return out
    monkeypatch.setattr(s, "_read", read)
    monkeypatch.setattr(mdl, "_snapshot_dir", lambda mid, rev: SNAP if cached else None)
    return s, asked


def test_a_load_that_works_never_turns_to_the_local_copy(monkeypatch):
    s, asked = reader(monkeypatch, online=("from", "the", "hub"))
    assert s._read_or_local(MID, None, None) == ("from", "the", "hub")
    assert asked == ["online"] and s.notice is None


def test_an_expired_sign_in_loads_the_copy_on_this_machine(monkeypatch):
    s, asked = reader(monkeypatch, online=expired())
    assert s._read_or_local(MID, None, None) == LOCAL
    assert asked == ["online", SNAP]
    assert "copy on this machine" in s.notice and "expired" in s.notice and "hf auth login" in s.notice
    s.unload()
    assert s.notice is None                       # it belongs to the model it came with


def test_no_network_loads_the_copy_without_blaming_the_sign_in(monkeypatch):
    s, _ = reader(monkeypatch, online=requests.ConnectionError("no route"))
    assert s._read_or_local(MID, None, None) == LOCAL
    assert "could not be reached" in s.notice and "expired" not in s.notice


@pytest.mark.parametrize("cached,local", [(False, LOCAL), (True, OSError("no weights here"))])
def test_an_expired_sign_in_without_a_whole_copy_says_how_to_sign_in(monkeypatch, cached, local):
    s, _ = reader(monkeypatch, online=expired(), local=local, cached=cached)
    with pytest.raises(ValueError, match="has expired.*hf auth login"):
        s._read_or_local(MID, None, None)
    assert s.notice is None


def test_other_errors_come_through_as_they_were(monkeypatch):
    first = OSError("no such model")
    s, _ = reader(monkeypatch, online=first, cached=False)
    with pytest.raises(OSError) as e:
        s._read_or_local(MID, None, None)
    assert e.value is first


def test_a_local_read_names_the_folder_and_never_the_model(monkeypatch):
    # transformers 4.57 looks some models up by name even under local_files_only (Qwen3's tokenizer)
    seen = []

    class Auto:
        @staticmethod
        def from_pretrained(source, **kw):
            seen.append((source, kw["revision"], kw["local_files_only"], kw["trust_remote_code"]))
    for name in ("AutoConfig", "AutoTokenizer", "AutoModelForCausalLM"):
        monkeypatch.setattr(mdl, name, Auto)
    monkeypatch.setattr(mdl, "_snapshot_dir", lambda mid, rev: SNAP)
    assert mdl.Session()._read(MID, "step1000", None, SNAP)[1] == SNAP      # the snapshot the recipe's hash is read from
    assert seen == [(SNAP, None, True, False)] * 3
    seen.clear()
    mdl.Session()._read(MID, "step1000", None)
    assert seen == [(MID, "step1000", False, False)] * 3
