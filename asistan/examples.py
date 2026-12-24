"""Soruya en çok benzeyen örnek soru-SQL çiftlerini bulur. API çağırmaz, ek paket istemez.

Benzerlik, sözcüklerin 3-5 harflik parçalarıyla ölçülür (TF-IDF ve kosinüs). Harf parçaları Türkçe ekleri ve
yazım hatalarını tolere eder: "siparişlerin", "siparis" ve "sipariss" büyük ölçüde aynı parçalardan oluşur.
"""

import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from .catalog import fold

POOL_FILE = Path(__file__).with_name("examples.sql")
COUNT = 3
MIN_SIMILARITY = 0.10  # altındaki eşleşmeler yalnızca "kaç", "hangi" gibi ortak sözcüklerden gelir


@dataclass
class Example:
    question: str
    sql: str


class ExamplePool:
    def __init__(self, path: Path = POOL_FILE):
        blocks = re.split(r"^-- Soru: ", path.read_text("utf-8"), flags=re.MULTILINE)[1:]
        self.examples = [Example(*(part.strip() for part in block.split("\n", 1))) for block in blocks]
        documents = [_pieces(example.question) for example in self.examples]
        seen_in = Counter(piece for document in documents for piece in document)
        # Az örnekte geçen parça ayırt edicidir, ağırlığı yüksektir.
        self.weights = {piece: math.log(len(documents) / count) + 1 for piece, count in seen_in.items()}
        self.vectors = [self._vector(document) for document in documents]

    def similar(self, question: str, count: int = COUNT) -> list[tuple[float, Example]]:
        """En benzerden başlayarak en fazla `count` örnek. Yeterince benzeyen yoksa boş liste."""
        wanted = self._vector(_pieces(question))
        scored = [(sum(weight * vector.get(piece, 0) for piece, weight in wanted.items()), example)
                  for vector, example in zip(self.vectors, self.examples)]
        scored.sort(key=lambda pair: -pair[0])
        return [pair for pair in scored[:count] if pair[0] >= MIN_SIMILARITY]

    def _vector(self, pieces: Counter) -> dict[str, float]:
        vector = {piece: (1 + math.log(count)) * self.weights[piece]
                  for piece, count in pieces.items() if piece in self.weights}
        length = math.sqrt(sum(value * value for value in vector.values())) or 1
        return {piece: value / length for piece, value in vector.items()}


def _pieces(text: str) -> Counter:
    words = (f" {word} " for word in re.findall(r"\w+", fold(text)))
    return Counter(word[start:start + size] for word in words for size in (3, 4, 5)
                   for start in range(len(word) - size + 1))
