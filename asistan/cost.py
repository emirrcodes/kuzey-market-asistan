"""Soru başına süre, token ve tahmini maliyet ölçümü."""

import statistics
import time

# 1 milyon token fiyatı, dolar (girdi, önbellekten girdi, çıktı). developers.openai.com, 23.12.2026
PRICES = {
    "gpt-6-luna": (0.10, 0.01, 0.50),
    "gpt-6.1-terra": (1.00, 0.05, 5.00),
    "gpt-6.2-sol": (2.00, 0.10, 10.00),
}


def cost_usd(model: str, usage: dict) -> float | None:
    """Liste fiyatıyla tahmin. Fiyatı bilinmeyen modelde None döner, sıfır yazıp yanıltmaz."""
    if model not in PRICES:
        return None
    fresh, cached, output = PRICES[model]
    return ((usage["input"] - usage["cached"]) * fresh + usage["cached"] * cached + usage["output"] * output) / 1e6


class Meter:
    """Oluşturulduğu andan `read` çağrılana kadar geçen süreyi ve harcanan tokenları ölçer. Soru hata verse de çalışır."""

    def __init__(self, llm):
        self.llm, self.before, self.started = llm, dict(llm.usage), time.monotonic()

    def read(self) -> dict:
        usage = {name: count - self.before[name] for name, count in self.llm.usage.items()}
        cost = cost_usd(self.llm.model, usage)
        return {"seconds": round(time.monotonic() - self.started, 2), "input_tokens": usage["input"],
                "cached_tokens": usage["cached"], "output_tokens": usage["output"],
                "cost_usd": None if cost is None else round(cost, 6)}


def summarize(measurements: list[dict]) -> dict:
    seconds = sorted(item["seconds"] for item in measurements)
    costs = [item["cost_usd"] for item in measurements if item["cost_usd"] is not None]
    return {
        "questions": len(measurements),
        "median_seconds": round(statistics.median(seconds), 2) if seconds else None,
        "p95_seconds": seconds[max(0, -(-95 * len(seconds) // 100) - 1)] if seconds else None,
        "mean_cost_usd": round(statistics.mean(costs), 6) if costs else None,
        "total_cost_usd": round(sum(costs), 6) if costs else None,
    }


def describe(measurement: dict) -> str:
    """'4,2 sn · 0,0021 $'"""
    cost = measurement["cost_usd"]
    text = f"{measurement['seconds']:.1f} sn · " + ("maliyet bilinmiyor" if cost is None else f"{cost:.4f} $")
    return text.replace(".", ",")
