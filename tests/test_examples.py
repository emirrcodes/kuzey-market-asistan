"""Benzer örnek seçimi."""

import json
from pathlib import Path

import pytest
from test_pipeline import FakeLLM, query

from asistan.database import open_guarded, run_select
from asistan.examples import COUNT, ExamplePool
from asistan.pipeline import Assistant, remember

ROOT = Path(__file__).resolve().parent.parent
POOL = ExamplePool()


@pytest.mark.parametrize("example", POOL.examples, ids=lambda example: example.question)
def test_every_example_runs_on_the_guarded_database(db_path, example):
    sql = example.sql.replace("{year}", "2025").replace("{today}", "2026-01-01")
    run_select(open_guarded(db_path), sql)


def test_pool_has_no_test_or_sample_question():
    def plain(text):
        return "".join(char for char in text.lower() if char.isalnum())
    asked = {plain(item.get("question") or "") for name in ("questions", "holdout", "holdout2", "human_test_questions_v1",
             "buyuk/acik_sorular", "buyuk/kapali_sorular", "bonus/sorular") for item in json.loads((ROOT / f"eval/{name}.json").read_text("utf-8"))}
    assert not asked & {plain(example.question) for example in POOL.examples}


@pytest.mark.parametrize("question", ["Nisan net cirosu", "NİSAN AYI NET CİRO NE KADAR", "nsan ayinin net cirsou ne kdr"])
def test_broken_spelling_finds_the_same_example(question):
    assert "{year} nisan ayının net cirosu ne kadar?" in [example.question for _, example in POOL.similar(question)]


def test_unrelated_text_gets_no_example():
    assert POOL.similar("merhaba") == [] and POOL.similar("") == [] and POOL.similar("???") == []


def test_examples_reach_the_model_with_the_databases_own_year(db_path):
    llm = FakeLLM(query("SELECT 1"), {"answer": "1"})
    Assistant(db_path, llm, use_examples=True).ask("Ağustos ayının net cirosu ne kadar?")
    last = llm.calls[0][-1]["content"]
    assert last.count("Örnek soru:") == COUNT and "'2025-04'" in last and "{year}" not in last and "{today}" not in last
    assert last.endswith("Soru: Ağustos ayının net cirosu ne kadar?")
    assert "Örnek soru:" not in json.dumps(llm.calls[1], ensure_ascii=False)  # cevap adımına gitmez


def test_examples_are_off_by_default(db_path):
    llm = FakeLLM(query("SELECT 1"), {"answer": "1"})
    Assistant(db_path, llm).ask("Ağustos ayının net cirosu ne kadar?")
    assert llm.calls[0][-1]["content"] == "Soru: Ağustos ayının net cirosu ne kadar?"


def test_relative_dates_in_examples_use_the_databases_last_day(db_path):
    llm = FakeLLM(query("SELECT 1"), {"answer": "1"})
    Assistant(db_path, llm, use_examples=True).ask("Son 30 günde kaç sipariş verildi?")
    assert "date('2026-01-01', '-30 days')" in llm.calls[0][-1]["content"]


def test_this_year_in_examples_is_not_the_busiest_year():
    this_year = [example for example in POOL.examples if "bu yıl" in example.question.lower().replace("i̇", "i")]
    assert len(this_year) == 2 and all("{year}" not in example.sql and "{today}" in example.sql for example in this_year)


def test_examples_are_not_stored_in_the_history(db_path):
    llm = FakeLLM(*[query("SELECT 1"), {"answer": "1"}] * 2)
    assistant = Assistant(db_path, llm, use_examples=True)
    history = remember([], "Nisan net cirosu", assistant.ask("Nisan net cirosu"))
    assert "Örnek soru:" not in json.dumps(history, ensure_ascii=False)
    assistant.ask("peki kasım?", history)
    assert "net cirosu ne kadar?" in llm.calls[2][-1]["content"]  # kısa devam sorusu önceki soruyla birlikte aranır
