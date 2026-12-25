# Bonus raporu

Ölçüm tarihi: 24 Aralık 2026. Model: `gpt-6.1-terra`, akıl yürütme düzeyi `low`. Bütün ölçümler canlı Worker üzerinden yapıldı. Zorunlu bölümün raporu [DEGERLENDIRME.md](DEGERLENDIRME.md) dosyasındadır, oradaki ölçümler değişmedi.

## Sonuç

| Bonus | Durum | Ölçülen etki |
| --- | --- | --- |
| Benzer örnek soru-SQL seçimi | Yapıldı, **varsayılan kapalı** (`--examples` açar) | %95,0'a karşı %95,4. Fark anlamlı değil, her soruya yaklaşık 370 token ekliyor |
| İlgili tablo seçimi | Denendi, **koda alınmadı** | %94,4. Doğruluk ve maliyet iyileşmedi, süre yalnızca %4 kısaldı |
| Süre ve tahmini maliyet | Yapıldı | 4,7 sn medyan, soru başına 0,0024 $ |
| Sohbet ekranı | Yapıldı, kayıtlı geçmişiyle | Gerçek terminalde ve Worker üzerinden denendi |
| Testler | 134'ten 302'ye çıktı | Koda bilerek konan 95 hatanın 95'ini yakalıyor. Sohbet ekranında ilk denemede kaçan 10'u için test eklendi |

Varsayılan ayarlarla modele giden metin, zorunlu bölümde ölçülen kodla **birebir aynıdır**. 100 soru ve birer devam sorusu üç veritabanında iki kodla da hazırlandı, 1.200 isteğin özeti eşit çıktı. Bu yüzden önceki raporun sayıları bu kod için de geçerlidir. Göreli tarih kuralı bundan sonra değişti, etkisi [ana raporda](DEGERLENDIRME.md#göreli-tarihler-gerçek-takvime-göre). Son kodla, temiz kurulumda, eski 75 soru yeniden soruldu: 75'te 75 doğru.

## Nasıl ölçüldü?

**Yeni sorular.** Eski sorular artık görülmüş sayılır. Bu yüzden 100 yeni soru yazdırıldı: 45 temiz yazılmış hesap, 20 tarih ve veri, 25 bozuk Türkçe, 10 analitik. Her soru uygun olduğu veritabanlarında soruldu, toplam 249 cevap. Soruları ve doğru SQL'i bir ajan yazdı. İkinci ajan bu SQL'leri görmeden kendi sorgularını yazdı, 100 sorunun hepsinde aynı sonuca vardı.

**Aynı koşullar.** Üç sürüm aynı anda, eşit yükle çalıştı. Örneksiz ve örnekli kod ikişer kez, tablo seçimli kod bir kez.

**Kör hakem.** Kodun geçiremediği cevaplar, ölçütle puanlananlar ve her sürümden rastgele 12 cevap karıştırılıp beş ayrı oturuma okutuldu. Hakemler hangi cevabın hangi sürümden geldiğini görmedi. Önceki rapordaki gibi, hakemin "savunulabilir" bulduğu cevap da doğru sayıldı.

**Karar kuralı sonuçlardan önce yazıldı** ([KARAR.md](../eval/bonus/KARAR.md)). Örnek seçiminin varsayılan olması için en az 2 puan kazandırması, tablo seçiminin kalması için doğruluğu bozmadan maliyeti ya da süreyi en az %5 düşürmesi gerekiyordu. Kural yazılırken yalnızca ilk 50 cevabın süreleri görülmüştü, doğruluk ve maliyet görülmemişti.

| 100 yeni soru, 249 cevap | Doğru | İlk SQL'i hatalı | Soru başına giriş tokenı | Önbellekten | Maliyet | Medyan süre |
| --- | --- | --- | --- | --- | --- | --- |
| Örneksiz, 1. koşu | 235 (%94,4) | 7 | 4.882 | %68 | 0,0035 $ | 7,8 sn |
| Örneksiz, 2. koşu | 238 (%95,6) | 9 | 4.931 | %76 | 0,0032 $ | 7,8 sn |
| Örnekli, 1. koşu | 237 (%95,2) | 8 | 5.316 | %63 | 0,0039 $ | 7,8 sn |
| Örnekli, 2. koşu | 238 (%95,6) | 4 | 5.237 | %78 | 0,0031 $ | 7,9 sn |
| Örnek ve tablo seçimi | 235 (%94,4) | 7 | 4.990 | %57 | 0,0041 $ | 7,5 sn |

Süreler 25 soru aynı anda sorulurken ölçüldü, sürümleri birbiriyle kıyaslamak içindir. Tek tek sorulunca süre [aşağıdadır](#süre-ve-maliyet). Aynı kodun iki koşusu arasında bile 1,2 puana ve %26 maliyete varan fark var. Bundan küçük farklara güvenilmez.

## Benzer örnek seçimi

**Nasıl çalışıyor?** `asistan/examples.sql` içinde 36 soru-SQL çifti var. Yeni soruya en çok benzeyen, en fazla üçü modele gösterilir. Benzerlik, sözcüklerin 3-5 harflik parçalarıyla ölçülür (TF-IDF). Bu yöntem Türkçe ekleri ve yazım hatalarını tolere eder, ek paket ya da API çağrısı istemez. "Peki nisan?" gibi kısa sorular önceki soruyla birlikte aranır. Örnekler test sorularından bağımsız yazıldı. Aynı işi soran 8 örnek fark edilip değiştirildi, birebir aynı soru olmadığını bir test denetliyor.

**Neden varsayılan değil?**

- **Doğrulukta anlamlı artış yok.** İki koşunun toplamında 498 cevabın 475'i doğru, örneksiz kodda 473'ü. Örnekler 7 cevabı düzeltti, 5 cevabı bozdu.
- **Eski sorularda da yok.** 1.194 cevapta %98,6'ya karşı %98,5.
- **Bedeli var.** Her soruya ortalama 370 token ekliyor. Bu kısım her soruda değiştiği için önbellekten okunmaz, yaklaşık 0,0004 dolar eder. İki koşuda ölçülen ortalama fark 0,0001 dolar çıktı, çünkü önbellek oranı koşudan koşuya değişiyor.

Tahminimiz: iş kuralları ve sık yapılan hatalar sistem prompt'unda zaten yazılı, örnekler yeni bilgi getirmiyor. Kalan hatalar da örnekle çözülecek türden değil. Şema büyürse ya da daha küçük bir modele geçilirse yeniden denenmeye değer, bu yüzden kodda bir seçenek olarak duruyor.

**Yolda çıkan sürpriz.** İlk denemede örnekler, ilk SQL'i hatalı soru sayısını 25'ten 95'e çıkardı (yaklaşık 1.200 soruda). En olası sebep örneklerin içeriği değil, tablo kısaltmasıydı. Örneklerde `order_items i` yazıyordu, model de bunu taklit ediyordu. Bu kısaltmayla biten sorguların %20'sinde ilk deneme hatalıydı. Örneksiz kodun kendi seçtiği `oi` kısaltmasında bu oran %4. 129 soruda dört kısaltma denendi. Hatalı ilk SQL oranı %5 ile %14 arasında değişti, en düşüğü `oi` oldu ve örnekler ona çevrildi (örneksiz kod aynı sorularda %2). Yukarıdaki tablo bu halini gösterir. Eski sorulardaki ölçüm çevirmeden önceki haline aittir. Hataları düzeltme döngüsü çözdüğü için doğruluk o denemede de düşmemişti.

## İlgili tablo seçimi: denedik, almadık

Bunu denemeden elemek istemedim. Verimsiz çıkarsa rapora yazmaya karar verdim.

Soruya göre yalnızca gerekli tabloların şeması gönderildi. Seçim sorudaki sözcüklere, benzer örneklerin kullandığı tablolara ve satış tablolarına bakıyordu. Gereken tabloları, önceki ölçümlerdeki 504 sorunun 499'unda buldu (%99). Yine de almadık:

- **Kazanacak yer az.** Veritabanı 6 tablo. Seçim, örnekli iki koşunun ortalamasına göre girişi yalnızca %5 kısalttı.
- **Önbelleği bozuyor.** Şema her soruda aynı olunca yirmide bir fiyatına okunur. Tablolar soruya göre değişince önbellekten okunan kısım %23 azaldı. Maliyet düşmedi, %17 arttı. Koşular arası oynama da bu büyüklükte olduğu için artış kesin değil, ama aranan kazanç da görünmüyor.
- **Süre eşiği geçmedi.** %4 kısaldı, aranan %5'ti.
- **Risk ekliyor.** Kaçırılan 5 soruda model gereken tabloyu hiç görmez.

Yüzlerce tablolu bir veritabanında durum tersine döner: şemanın tamamı prompt'a sığmaz, seçim zorunlu olur.

## Süre ve maliyet

`--question` ve sohbet ekranı, her cevabın altında süreyi ve tahmini maliyeti yazar. Toplu çalıştırmada `results.json` biçimi değişmez, ölçümler yanındaki `results.olcum.json` dosyasına gider: soru başına saniye, giriş, önbellek ve çıkış tokenı, dolar, sonunda özet.

| Son kod, 75 soru, tek tek | |
| --- | --- |
| Medyan süre | 4,7 sn |
| Yüzde 95'i | 9,7 sn altında |
| Soru başına ortalama maliyet | 0,0024 $ |
| Toplam | 0,18 $ |

- Maliyet OpenAI liste fiyatıyla hesaplanan bir **tahmindir**, faturadan okunmaz. Fiyatı bilinmeyen bir modelde sıfır değil "maliyet bilinmiyor" yazar.
- Toplu çalıştırmada hata veren soru da ölçülür, çünkü o da para harcar.
- Ölçüm dosyası yazılamazsa sorular durmaz.

## Sohbet ekranı

![Sohbet ekranı](sohbet.svg)

Web arayüzü değil, sağlam bir komut satırı istedim. İlk sürüm satır satır yazan sade bir ekrandı ve bir sohbetin içindeymişim gibi hissettirmiyordu. Bu yüzden Textual ile tam ekran bir uygulamaya çevirdik. Hafıza zorunlu bölümde ölçülen hafızanın aynısıdır: konuşmanın tamamı her soruda modele gider.

- **Ekranda yalnızca gereken var:** soru, cevap, varsayım, süre ve maliyet. SQL ve bütün satırlar istenince açılır. Ekranda gereksiz bilgi olmasın istedim.
- **Sohbetler kalıcı.** Solda listelenir, seçilince kaldığı yerden sürer, silinince dosyası gerçekten silinir. Her soru dosyaya ek satır olarak yazılır. Aynı sohbet iki pencerede açıkken birbirinin sorusunu silmez (40 eşzamanlı yazarla denendi, 400 kaydın 400'ü yerinde).
- **Esc yalnızca o soruyu durdurur.** Cevap ayrı bir iş parçacığında beklenir, ekran donmaz. İptal edilen sorunun geç gelen cevabı ne ekrana ne dosyaya yazılır, maliyeti de sonraki soruya eklenmez. Çalışan SQL de durur.
- **Sayılar kesilmez.** Sığmayan tablo kendi içinde sağa kayar.
- **Açıp kapatınca ekran titremez.** Textual yeni yerleşimi önce çizip kaydırmayı sonraki karede yapıyordu, içerik bir an yanlış yerde görünüyordu. Gerçek terminale basılan her kare kaydedildi: SQL ve tablo açıp kapatılan 39 denemenin 23'ünde bu oluyordu. Kaydırma yerleşimle aynı kareye alındı, son kodla 37 denemenin hiçbirinde olmuyor. Kareler ayrıca hangi sürüme ait olduğu söylenmeden bir yapay zekâya görüntü olarak inceletildi, o da aynı sonuca vardı.
- **Geri soruya cevap.** Asistan bir şey sorarsa sohbette ya da `--question` ile terminalde cevaplanabilir. Girdi ya da çıktı terminal değilse ve `--batch` ile çalışınca beklemez.

## Güvenlik

- **Veritabanındaki metin terminali yönetemez.** Bir ürün adına ekranı silen ya da pencere başlığını değiştiren görünmez karakterler konabilir. Hepsi yazdırılmadan önce atılıyor.
- **Metin komut sayılmaz.** Textual köşeli parantezleri biçim ya da tıklama komutu olarak yorumlayabilir. Modelden, veritabanından ve kullanıcıdan gelen metin bu yorumdan geçmeden, düz yazı olarak gösterilir.
- **Cevaplar düz metin gösterilir.** İlk sürüm Markdown yorumluyordu. İnceleme, bunun gizlenmiş bir karakteri maskelemeden sonra geri getirebildiğini gösterdi.
- **Kayıtlı sohbetler** yalnızca sahibine açıktır (0600), kullanıcının yazdığı e-posta maskelenerek kaydedilir. Sonuç satırları, yani müşteri adları düz metin durur.
- E-posta ve salt okuma korumaları değişmedi, eski testlerin hepsi geçiyor.

### İncelemelerde bulunanlar

Yeni kod bağımsız bir yapay zekâ incelemesinden iki tur, tam ekran sohbet ayrıca üç tur geçti. Düzeltilenlerin önemlileri:

- İçinde `interrupted` geçen bir tablo adı programı durduruyordu, çünkü hata metni Ctrl+C sanılıyordu.
- Eski listeden açılan sohbet, arada sorulan soruları kaybediyordu. Kayıt biçimi bu yüzden değişti.
- `--out` bir klasörü gösterirse klasörün adı değişiyordu.
- Disk dolunca yarım yazılan soru sessizce kayboluyordu.
- Yazılamayan her dosya geride bir geçici dosya bırakıyordu.
- İptal, sorgu başlamak üzereyken gelirse eski ve yeni soru aynı veritabanı bağlantısında kilitleniyordu. Artık her soru kendi bağlantısını açıyor.
- Çok hızlı yazılan `/sql` komutu başka bir komutu çalıştırabiliyordu, çünkü menü bir harf geriden geliyordu.
- Tarihi bozuk tek bir kayıt bütün sohbet ekranının açılmasını engelliyordu.
- Silme sorusu açıkken başka pencerede sohbete eklenen soru, görülmeden siliniyordu.

Bilerek bırakılanlar: bilgisayarın sahibi kendi sohbet dosyasını başka bir dosyaya bağlarsa program bunu denetlemez. Gerçek terminal açıp başına kimseyi koymayan bir betikte `--question` geri soruya cevap bekler.

## Yeni sorularda kalan hatalar

Beş koşunun her birinde 11-14 cevap yanlış. Çoğu üç soruda toplanıyor. Bu üçü beş koşunun hepsinde yanlış, yani kaynağı örnek ya da tablo seçimi değil. Zorunlu bölümün prompt'u bonuslarda değiştirilmediği için düzeltilmedi:

| Soru | Ne oldu? |
| --- | --- |
| "her ay satış yaptığımız kaç çeşit ürün var ya? 12 ayın hiçbirini boş geçmicek" | Her ayın çeşit sayısını listeledi. Sorulan, 12 ayın hepsinde satılan ürünlerdi. |
| "bi sepetten indirim de var geri ödeme de.. geri ödeme indirimden coksa aradaki farkları toplasan" | İndirimi hiç olmayan sepetleri de kattı. |
| "iade sonrası ciroyu tahmin ederken 14 gün beklemek yeterli mi?" | Sayılar doğru. Erken raporda net cironun olduğundan yüksek görüneceğini açıkça söylemedi. |

Yeni sorularda oran %95. Önceki kapalı sette ilk ölçüm %98,6, o günkü son kodla tekrar %98,0 idi. Bu set daha zor yazıldı: temiz ve tarihli sorularda 156 cevabın 155-156'sı doğru, bozuk Türkçede 63'ün 56'sı, analitikte 30'un 24-26'sı. Kodun geçirdiği cevaplardan rastgele 60'ını hakem de okudu, 1'i yanlış çıktı.

## Sınırlar

- 100 soru küçük farkları göstermez. Örnek seçiminin 1-2 puanlık bir etkisi olsaydı bu ölçüm onu gürültüden ayıramazdı.
- Soruları, cevap anahtarını ve hakemliği yine yapay zekâ yaptı.
- Tablo seçimi bir kez çalıştırıldı ve yalnızca örnek seçimiyle birlikte ölçüldü.
- Repoda beş koşunun ve eski sorulardaki koşunun bütün cevapları var. Kısaltma denemesi, rastgele tablolar ve bilerek bozulan kod gibi küçük denemelerin ham kayıtları yok.
- Sohbet ekranı macOS'ta, Python 3.12 ve 3.13 ile denendi. Windows'ta denenmedi.

## Yeniden çalıştırmak

```bash
python eval/make_db.py eval/ikinci.db
python eval/buyuk/make_ucuncu.py ecommerce_dev.db eval/ucuncu.db

# --examples ekleyince örnek seçimi açılır. Her koşuya ayrı bir --state dosyası verin.
python eval/run_dialogs.py --items eval/bonus/sorular.json --db dev=ecommerce_dev.db ikinci=eval/ikinci.db ucuncu=eval/ucuncu.db --state durum-bonus.json
python eval/score_dialogs.py --key eval/bonus/anahtar.json --state durum-bonus.json --db dev=ecommerce_dev.db ikinci=eval/ikinci.db ucuncu=eval/ucuncu.db --out puan-bonus.json
```

Geri soru sorulan konuşmaların nasıl sürdürüldüğü [ana raporda](DEGERLENDIRME.md#yeniden-çalıştırmak) yazıyor.

Bu komutlar makine puanını verir. Bütün cevaplar ve hakem gerekçeleri `eval/bonus/sonuc-*.json` dosyalarındadır. 75 soruluk toplu koşunun ham çıktısı `toplu-75.json`, süre ve maliyeti `toplu-75.olcum.json` dosyasındadır. Yeni sorulardaki beş koşu 4,4 dolar, eski sorulardaki örnekli koşu 3,9 dolar tuttu. Küçük denemelerle toplam yaklaşık 11 dolar.
