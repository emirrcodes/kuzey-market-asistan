# Değerlendirme raporu

> **Durum: model ölçümü henüz çalıştırılmadı.** Aşağıda yalnızca yöntem var. Doğruluk sonuçları ve hata analizi ölçümden sonra eklenecek.

## Yöntem

- **Sorular:** Case'teki 7 soru, sistemi geliştirirken kullanılan 38 yeni soru (`eval/questions.json`) ve geliştirme bitene kadar çalıştırılmayan 15 saklı soru (`eval/holdout.json`). Kolay, orta, zor, belirsiz ve davranış soruları içerir.
- **Veritabanları:** Verilen geliştirme veritabanı ve `eval/make_db.py` ile üretilen, aynı şemalı ama farklı verili ikinci bir veritabanı. İkincisi üç seviyeli kategori, aynı satıra birden fazla iade, yıl sınırını saat farkıyla geçen siparişler ve gizli talimatlar içerir.
- **Doğru cevaplar:** Sistemden bağımsız, elle yazılmış SQL'lerle her veritabanında yeniden hesaplanır. Case'teki altı sayısal cevapla birebir aynıdır.
- **Ne geçer sayılır:** Sonuç satırları doğru olmalı, cevap metni aynı değerleri söylemeli, beklenen varsayım yazılmalı, e-posta sızmamalı ve veritabanı dosyası değişmemelidir.
- **Tekrar:** Her soru birkaç kez çalıştırılır, çünkü model aynı soruya farklı cevap verebilir.

Ölçüm aracının kendisi de test edilir (`tests/test_eval.py`): bilinen yanlış cevapları geçirmemeli, doğru cevapları düşürmemelidir.
