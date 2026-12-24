"""Süre ve maliyet ölçümü."""

import json

import pytest
from test_pipeline import FakeLLM, query

import ask
from asistan.cost import Meter, cost_usd, describe, summarize
from asistan.llm import LLMError
from asistan.pipeline import Assistant


class CountingLLM(FakeLLM):
    def complete(self, messages, schema):
        for name, count in (("input", 1000), ("cached", 400), ("output", 100)):
            self.usage[name] += count
        return super().complete(messages, schema)


def test_cost_uses_the_cheaper_price_for_cached_tokens():
    usage = {"input": 1_000_000, "cached": 400_000, "output": 100_000}
    assert cost_usd("gpt-6.1-terra", usage) == pytest.approx(0.6 * 1.00 + 0.4 * 0.05 + 0.1 * 5.00)
    assert cost_usd("bilinmeyen-model", usage) is None


def test_meter_counts_only_its_own_question():
    llm = CountingLLM({}, {}, {})
    llm.complete([], {})
    meter = Meter(llm)
    llm.complete([], {})
    llm.complete([], {})
    assert (meter.read()["input_tokens"], meter.read()["cached_tokens"], meter.read()["output_tokens"]) == (2000, 800, 200)


def test_describe_never_shows_an_unknown_price_as_zero():
    assert describe({"seconds": 4.21, "cost_usd": 0.00213}) == "4,2 sn · 0,0021 $"
    assert describe({"seconds": 4.21, "cost_usd": None}) == "4,2 sn · maliyet bilinmiyor"


def test_summary():
    summary = summarize([{"seconds": second, "cost_usd": 0.002} for second in range(1, 101)])
    assert (summary["median_seconds"], summary["p95_seconds"], summary["total_cost_usd"]) == (50.5, 95, 0.2)
    assert summarize([])["median_seconds"] is None


def test_batch_writes_measurements_next_to_the_results(db_path, tmp_path):
    llm = CountingLLM(query("SELECT 1"), {"answer": "1"}, LLMError("bağlantı koptu"))
    out = tmp_path / "results.json"
    ask.ask_batch(Assistant(db_path, llm), [{"id": "a", "question": "x"}, {"id": "b", "question": "y"}], str(out))
    results, measured = json.loads(out.read_text("utf-8")), json.loads((tmp_path / "results.olcum.json").read_text("utf-8"))
    assert all(list(record) == ["id", "question", "sql", "rows", "answer"] for record in results)  # biçim değişmedi
    assert [item["id"] for item in measured["questions"]] == ["a", "b"]  # hata veren soru da ölçülür
    assert [item["input_tokens"] for item in measured["questions"]] == [2000, 1000]
    assert measured["summary"]["questions"] == 2 and measured["model"] == "gpt-6.1-terra"


def test_empty_batch_does_not_keep_the_previous_measurements(db_path, tmp_path):
    (tmp_path / "results.olcum.json").write_text('{"summary": {"questions": 2}}', "utf-8")
    assert ask.ask_batch(Assistant(db_path, FakeLLM()), [], str(tmp_path / "results.json")) == 0
    assert json.loads((tmp_path / "results.olcum.json").read_text("utf-8"))["summary"]["questions"] == 0


def test_output_path_that_is_a_folder_is_left_alone(tmp_path):
    (tmp_path / "klasor").mkdir()
    (tmp_path / "klasor" / "dosya").write_text("içerik", "utf-8")
    with pytest.raises(OSError):
        ask.prepare_output(str(tmp_path / "klasor"))
    assert [path.name for path in tmp_path.iterdir()] == ["klasor"] and (tmp_path / "klasor" / "dosya").exists()


def test_unwritable_measurement_file_does_not_stop_the_batch(db_path, tmp_path):
    (tmp_path / "results.olcum.json").mkdir()
    llm = CountingLLM(*[query("SELECT 1"), {"answer": "1"}] * 2)
    out = tmp_path / "results.json"
    assert ask.ask_batch(Assistant(db_path, llm), [{"id": 1, "question": "a"}, {"id": 2, "question": "b"}], str(out)) == 0
    assert len(json.loads(out.read_text("utf-8"))) == 2 and not list(tmp_path.glob("*.tmp"))


@pytest.mark.parametrize("name", ["results.json", "results.olcum.json", "results.json.onceki"])
def test_no_output_file_overwrites_the_questions(db_path, tmp_path, monkeypatch, capsys, name):
    questions = tmp_path / name
    questions.write_text('[{"id": 1, "question": "a"}]', "utf-8")
    monkeypatch.setattr("sys.argv", ["ask.py", "--db", db_path, "--batch", str(questions), "--out", str(tmp_path / "results.json")])
    with pytest.raises(SystemExit):
        ask.parse_args()
    assert "girdi dosyasını gösteriyor" in capsys.readouterr().err
