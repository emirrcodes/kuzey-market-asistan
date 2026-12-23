# Tasarım notu: 200 tablolu Oracle ortamına taşımak

Bu projede güvenliği sağlayan şey prompt değil, modelin eriştiği veritabanının kendisi: e-posta orada yok, yazma yetkisi yok. Oracle'da da aynı ilkeyi korurdum. Değişecek olan, bu sınırı benim kodum yerine veritabanının uygulamasıdır.

**Güvenlik.** Bellek kopyası bu ölçekte çalışmaz. Sorgular, yalnızca onaylı view'lara `SELECT` yetkisi olan ayrı bir hesapla, mümkünse raporlama kopyasında (Active Data Guard) çalışır. Kişisel sütunlar view'lara hiç girmez. Yalnızca çıktıyı maskeleyen Data Redaction tek başına yetmez: gizli sütun `WHERE` içinde kullanılarak değeri tahmin edilebilir. Süre ve kaynak sınırını Resource Manager, satır sınırını uygulama koyar. Oracle'da bir `SELECT`, özerk işlem (autonomous transaction) kullanan bir PL/SQL fonksiyonu üzerinden yazma yapabilir, bu yüzden `EXECUTE` yetkileri de kısıtlanır. Her soru, SQL ve kullanıcı denetim kaydına yazılır.

**Yetkilendirme.** Bugün herkes her şeyi görüyor. Gerçekte bölge müdürü yalnızca kendi bölgesini görmelidir. Kullanıcı kimliği SSO'dan veritabanı oturumuna taşınır, satır kısıtını VPD politikaları uygular. Bu kural prompt'a ya da üretilen SQL'e bırakılmaz: model filtreyi unutsa da veri gelmemelidir. Bedeli, bağlantı havuzunun ve önbelleğin kullanıcı bağlamına göre ayrılmasıdır.

**Şema boyutu.** 200 tabloyu prompt'a koymak hem pahalıdır hem de yanlış tablo seçimini artırır. Önce soruya uygun 5-10 tablo seçilir: tablo açıklamaları üzerinde arama ve yabancı anahtar komşuları. Asıl iş açıklamaların kalitesidir. Bu yüzden önce en çok sorulan alan için 15-20 view'lık, ciro gibi tanımların tek yerde durduğu bir anlam katmanı kurardım. Kapsam daralır ama ciro her cevapta aynı hesaplanır. Yanlış tablo seçimi yeni bir hata türüdür ve ayrıca ölçülür.

**SQL lehçesi.** `strftime` yerine `TRUNC` ve `AT TIME ZONE`, `LIMIT` yerine `FETCH FIRST` gelir. Oracle'da boş metin `NULL` sayılır, `DATE` saat de içerir. Türkçe karşılaştırma `NLS_SORT` ile veritabanında çözülebilir. Sorgu çalışmadan önce bir ayrıştırıcıyla (sqlglot) tablo listesi denetlenir ve `EXPLAIN PLAN` ile aşırı pahalı olanlar durdurulur. Test setinin doğru cevapları da Oracle üzerinde yeniden yazılır.

**Maliyet.** LLM ücreti tablo seçimi, prompt önbelleği ve kolay soruları küçük modele yönlendirmekle düşer. Asıl risk, kötü bir sorgunun üretim veritabanını yavaşlatmasıdır. Sık sorulanlar için onaylı sorgu şablonları hem ucuz hem daha güvenilirdir.

**Kişisel veri ve model.** Sonuç satırları modele gider. Bankacılıkta müşteri verisinin yurt dışındaki bir servise çıkması KVKK ve BDDK açısından engel olabilir. Seçenekler, kurum içinde çalışan bir model ya da satırları modele göstermeden cevabı şablonla yazmaktır. İlki doğruluktan, ikincisi anlatım kalitesinden ödün verir. Hukuk görüşü alınana kadar ikincisiyle başlardım.

**Geçiş sırası.** Tek ekip, tek alan, salt okunur view'lar ve cevabın yanında gösterilen SQL ile başlar. Gerçek sorulardan test seti büyütülür. Doğruluk ölçülmeden yeni alan açılmaz.
