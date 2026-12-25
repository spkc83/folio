"""The prompt cache: which part of a prompt is marked for reuse, and what each call costs."""
import types

import pytest
from pydantic import BaseModel

from living_reports.harness import llm, providers
from living_reports.harness.llm import CUT, call_json, record_usage, turn_cost


class Out(BaseModel):
    a: int


def reply(**usage):
    details = types.SimpleNamespace(cached_tokens=usage.get("read", 0), cache_write_tokens=usage.get("write", 0))
    return types.SimpleNamespace(
        usage=types.SimpleNamespace(prompt_tokens=2000, completion_tokens=100, prompt_tokens_details=details),
        choices=[types.SimpleNamespace(message=types.SimpleNamespace(content='{"a": 1}'))])


@pytest.fixture
def sent(store, monkeypatch):
    """The keyword arguments of each call to the OpenAI client."""
    calls = []
    client = types.SimpleNamespace(chat=types.SimpleNamespace(completions=types.SimpleNamespace(
        create=lambda **kw: calls.append(kw) or reply(read=1500, write=0))))

    def init(self):
        self._client = client

    monkeypatch.setattr(providers._OpenAIBackend, "__init__", init)
    monkeypatch.setattr(providers._OllamaBackend, "__init__", init)
    monkeypatch.setattr(llm, "_generate", providers.generate)
    yield calls


def use(monkeypatch, model, mode="auto"):
    monkeypatch.setenv("LR_SMALL_MODEL", model)
    monkeypatch.setenv("LR_PROMPT_CACHE", mode)


def test_the_part_before_the_cut_is_marked(sent, monkeypatch):
    use(monkeypatch, "gpt-6-luna")
    call_json(f"rules and data{CUT}the draft", Out, "small", "t1")
    first, second = sent[0]["messages"][0]["content"]
    assert (first["text"], second["text"]) == ("rules and data", "the draft")
    assert first["prompt_cache_breakpoint"] == {"mode": "explicit"} and "prompt_cache_breakpoint" not in second
    assert sent[0]["extra_body"] == {"prompt_cache_options": {"mode": "explicit"}}


def test_a_prompt_that_ends_at_the_cut_has_no_empty_part(sent, monkeypatch):
    use(monkeypatch, "gpt-6-luna")
    call_json(f"rules and data{CUT}", Out, "small", "t1")
    assert [p["text"] for p in sent[0]["messages"][0]["content"]] == ["rules and data"]


def test_a_prompt_with_no_reuse_writes_no_cache(sent, monkeypatch):
    """The default of the provider writes the whole prompt, at a higher price than plain input."""
    use(monkeypatch, "gpt-6-luna")
    call_json("a question", Out, "small", "t1")
    assert sent[0]["messages"][0]["content"] == "a question"
    assert sent[0]["extra_body"] == {"prompt_cache_options": {"mode": "explicit"}}


def test_off_marks_nothing_and_provider_sends_nothing(sent, monkeypatch):
    use(monkeypatch, "gpt-6-luna", "off")
    call_json(f"rules{CUT}draft", Out, "small", "t1")
    assert sent[0]["messages"][0]["content"] == "rulesdraft"
    assert sent[0]["extra_body"] == {"prompt_cache_options": {"mode": "explicit"}}
    use(monkeypatch, "gpt-6-luna", "provider")
    call_json(f"rules{CUT}draft", Out, "small", "t1")
    assert sent[1]["messages"][0]["content"] == "rulesdraft" and "extra_body" not in sent[1]


@pytest.mark.parametrize("model", ["ollama/qwen2.5-coder:1.5b", "gpt-5-nano"])
def test_a_model_with_no_cache_price_gets_a_plain_prompt(sent, monkeypatch, model):
    use(monkeypatch, model)
    call_json(f"rules{CUT}draft", Out, "small", "t1")
    assert sent[0]["messages"][0]["content"] == "rulesdraft" and "extra_body" not in sent[0]


def test_the_cost_uses_the_prices_of_the_cache(sent, monkeypatch):
    use(monkeypatch, "gpt-6-luna")
    call_json(f"rules{CUT}draft", Out, "small", "t1")
    # 500 plain at $0.10, 1500 read at $0.01, 100 out at $0.50, for each million.
    assert turn_cost("t1").usd == pytest.approx((500 * 0.10 + 1500 * 0.01 + 100 * 0.50) / 1e6)
    record_usage("t2", "gpt-6-luna", "small", 2000, 100, 0, 1500)
    assert turn_cost("t2").usd == pytest.approx((500 * 0.10 + 1500 * 0.125 + 100 * 0.50) / 1e6)


def test_an_old_ledger_gets_the_new_columns(tmp_path):
    import sqlite3

    from living_reports.store.sqlite import Store
    path = tmp_path / "app.sqlite"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE llm_usage (turn_id TEXT, model TEXT, tier TEXT, input_tokens INTEGER, "
                "output_tokens INTEGER, created_at TEXT)")
    con.execute("INSERT INTO llm_usage VALUES ('t', 'gpt-6-luna', 'small', 10, 1, 'now')")
    con.commit()
    con.close()
    row = Store(path).row("SELECT input_tokens, cached_tokens, cache_write_tokens FROM llm_usage")
    assert tuple(row) == (10, 0, 0)


def test_anthropic_marks_the_same_part_and_counts_it(store, monkeypatch):
    calls = []
    usage = types.SimpleNamespace(input_tokens=500, output_tokens=100, cache_read_input_tokens=1500,
                                  cache_creation_input_tokens=0)
    client = types.SimpleNamespace(messages=types.SimpleNamespace(create=lambda **kw: calls.append(kw) or
             types.SimpleNamespace(usage=usage, content=[types.SimpleNamespace(text="{}")])))
    monkeypatch.setattr(providers._AnthropicBackend, "__init__", lambda self: setattr(self, "_client", client))
    out = providers.generate("rulesdraft", model="claude-x", cache_cuts=[5])
    first, second = calls[0]["messages"][0]["content"]
    assert first == {"type": "text", "text": "rules", "cache_control": {"type": "ephemeral"}}
    assert second == {"type": "text", "text": "draft"}
    assert (out.input_tokens, out.cached_tokens) == (2000, 1500)
