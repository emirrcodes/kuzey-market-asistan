-- Örnek soru-SQL havuzu. Her soruda en benzer birkaçı modele gösterilir (examples.py).
-- Test sorularından bağımsız yazıldı. {year} (en çok siparişin olduğu yıl) ve {today} (son sipariş günü) çalışma anında veritabanından doldurulur.

-- Soru: {year} eylülünde en yoğun gün hangisiydi, o gün kaç sipariş geldi?
SELECT date(order_ts, '+3 hours') AS "Gün", COUNT(*) AS "Sipariş sayısı"
FROM orders
WHERE strftime('%Y-%m', order_ts, '+3 hours') = '{year}-09'
GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 1;

-- Soru: Siparişler haftanın günlerine nasıl dağılıyor?
SELECT CASE strftime('%w', order_ts, '+3 hours')
        WHEN '1' THEN 'Pazartesi' WHEN '2' THEN 'Salı' WHEN '3' THEN 'Çarşamba' WHEN '4' THEN 'Perşembe'
        WHEN '5' THEN 'Cuma' WHEN '6' THEN 'Cumartesi' ELSE 'Pazar' END AS "Gün",
    COUNT(*) AS "Sipariş sayısı"
FROM orders
GROUP BY 1 ORDER BY (strftime('%w', order_ts, '+3 hours') + 6) % 7;

-- Soru: Öğleden önce mi sonra mı daha çok sipariş geliyor?
SELECT CASE WHEN strftime('%H', order_ts, '+3 hours') < '12' THEN 'Öğleden önce' ELSE 'Öğleden sonra' END AS "Zaman",
    COUNT(*) AS "Sipariş sayısı"
FROM orders
GROUP BY 1 ORDER BY 2 DESC;

-- Soru: {year} yılında çeyrek çeyrek sipariş sayıları nasıl?
SELECT strftime('%Y', order_ts, '+3 hours') || '-Q' || ((strftime('%m', order_ts, '+3 hours') + 2) / 3) AS "Çeyrek",
    COUNT(*) AS "Sipariş sayısı"
FROM orders
WHERE strftime('%Y', order_ts, '+3 hours') = '{year}'
GROUP BY 1 ORDER BY 1;

-- Soru: Son 30 günde kaç sipariş verildi?
SELECT COUNT(*) AS "Sipariş sayısı"
FROM orders
WHERE date(order_ts, '+3 hours') > date('{today}', '-30 days') AND date(order_ts, '+3 hours') <= '{today}';

-- Soru: Bekleyen siparişlerin en eskisi hangi tarihte verilmiş?
SELECT date(MIN(order_ts), '+3 hours') AS "En eski bekleyen sipariş"
FROM orders
WHERE status = 'pending';

-- Soru: {year} yılında iptal oranımız aylara göre yüzde kaç?
SELECT strftime('%Y-%m', order_ts, '+3 hours') AS "Ay",
    ROUND(100.0 * SUM(status = 'cancelled') / COUNT(*), 2) AS "İptal oranı (%)"
FROM orders
WHERE strftime('%Y', order_ts, '+3 hours') = '{year}'
GROUP BY 1 ORDER BY 1;

-- Soru: Ücretsiz kargoyla giden siparişlerin payı nedir?
SELECT ROUND(100.0 * SUM(shipping_fee = 0) / COUNT(*), 2) AS "Ücretsiz kargo payı (%)"
FROM orders
WHERE status <> 'cancelled';

-- Soru: {year} yılının en çok ciro yapılan 3 günü hangileri?
SELECT date(o.order_ts, '+3 hours') AS "Gün", ROUND(SUM(oi.quantity * oi.unit_price - oi.discount_amount), 2) AS "Ciro"
FROM orders o JOIN order_items oi ON oi.order_id = o.order_id
WHERE o.status <> 'cancelled' AND strftime('%Y', o.order_ts, '+3 hours') = '{year}'
GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 3;

-- Soru: Kargo ücretleri dahil müşterilerden toplam ne kadar tahsil ettik?
SELECT ROUND(
    (SELECT COALESCE(SUM(oi.quantity * oi.unit_price - oi.discount_amount), 0)
     FROM orders o JOIN order_items oi ON oi.order_id = o.order_id WHERE o.status <> 'cancelled')
    + (SELECT COALESCE(SUM(shipping_fee), 0) FROM orders WHERE status <> 'cancelled'), 2) AS "Kargo dahil toplam";

-- Soru: Kuponlu ve kuponsuz siparişlerin iptal oranı nedir?
SELECT CASE WHEN COALESCE(TRIM(coupon_code), '') = '' THEN 'Kuponsuz' ELSE 'Kuponlu' END AS "Sipariş türü",
    COUNT(*) AS "Sipariş sayısı", ROUND(100.0 * SUM(status = 'cancelled') / COUNT(*), 2) AS "İptal oranı (%)"
FROM orders
GROUP BY 1 ORDER BY 1;

-- Soru: Yıllara göre ciro ve bir önceki yıla göre değişimi yüzde kaç?
WITH yillik AS (
    SELECT strftime('%Y', o.order_ts, '+3 hours') AS yil, SUM(oi.quantity * oi.unit_price - oi.discount_amount) AS ciro
    FROM orders o JOIN order_items oi ON oi.order_id = o.order_id
    WHERE o.status <> 'cancelled' GROUP BY 1)
SELECT yil AS "Yıl", ROUND(ciro, 2) AS "Ciro",
    ROUND(100.0 * (ciro - LAG(ciro) OVER (ORDER BY yil)) / LAG(ciro) OVER (ORDER BY yil), 2) AS "Değişim (%)"
FROM yillik ORDER BY yil;

-- Soru: {year} başından itibaren birikimli ciro ay ay nasıl ilerledi?
WITH aylik AS (
    SELECT strftime('%Y-%m', o.order_ts, '+3 hours') AS ay, SUM(oi.quantity * oi.unit_price - oi.discount_amount) AS ciro
    FROM orders o JOIN order_items oi ON oi.order_id = o.order_id
    WHERE o.status <> 'cancelled' AND strftime('%Y', o.order_ts, '+3 hours') = '{year}' GROUP BY 1)
SELECT ay AS "Ay", ROUND(SUM(ciro) OVER (ORDER BY ay), 2) AS "Birikimli ciro"
FROM aylik ORDER BY ay;

-- Soru: Hangi kategoride brüt tutara göre daha çok indirim yapıyoruz?
SELECT c.name AS "Kategori", ROUND(100.0 * SUM(oi.discount_amount) / SUM(oi.quantity * oi.unit_price), 2) AS "İndirim oranı (%)"
FROM orders o JOIN order_items oi ON oi.order_id = o.order_id
JOIN products p ON p.product_id = oi.product_id JOIN categories c ON c.category_id = p.category_id
WHERE o.status <> 'cancelled'
GROUP BY c.category_id ORDER BY 2 DESC, 1 LIMIT 1;

-- Soru: Bir siparişte ortalama kaç farklı ürün oluyor?
SELECT ROUND(AVG(cesit), 2) AS "Ortalama ürün çeşidi"
FROM (SELECT COUNT(DISTINCT oi.product_id) AS cesit
      FROM orders o JOIN order_items oi ON oi.order_id = o.order_id
      WHERE o.status <> 'cancelled' GROUP BY o.order_id);

-- Soru: {year} nisan ayının net cirosu ne kadar?
SELECT ROUND(COALESCE(SUM(oi.quantity * oi.unit_price - oi.discount_amount - COALESCE(ret.iade, 0)), 0), 2) AS "Net ciro"
FROM orders o JOIN order_items oi ON oi.order_id = o.order_id
LEFT JOIN (SELECT order_item_id, SUM(refund_amount) AS iade FROM returns GROUP BY 1) ret ON ret.order_item_id = oi.order_item_id
WHERE o.status <> 'cancelled' AND strftime('%Y-%m', o.order_ts, '+3 hours') = '{year}-04';

-- Soru: En az 20 adet satan ürünler içinde iade oranı en yüksek 5 ürün hangisi?
SELECT p.name AS "Ürün", SUM(oi.quantity) AS "Satılan adet",
    ROUND(100.0 * SUM(COALESCE(ret.adet, 0)) / SUM(oi.quantity), 2) AS "İade oranı (%)"
FROM orders o JOIN order_items oi ON oi.order_id = o.order_id JOIN products p ON p.product_id = oi.product_id
LEFT JOIN (SELECT order_item_id, SUM(quantity) AS adet FROM returns GROUP BY 1) ret ON ret.order_item_id = oi.order_item_id
WHERE o.status <> 'cancelled'
GROUP BY p.product_id HAVING SUM(oi.quantity) >= 20 ORDER BY 3 DESC, 1 LIMIT 5;

-- Soru: Siparişin üzerinden 30 gün geçtikten sonra yapılan kaç iade var?
SELECT COUNT(*) AS "İade sayısı"
FROM returns ret JOIN order_items oi ON oi.order_item_id = ret.order_item_id JOIN orders o ON o.order_id = oi.order_id
WHERE julianday(ret.return_date) - julianday(date(o.order_ts, '+3 hours')) > 30;

-- Soru: {year} ağustosunda yapılan iadelerin yüzde kaçı yine ağustosta verilen siparişlerden?
SELECT ROUND(100.0 * SUM(strftime('%Y-%m', o.order_ts, '+3 hours') = '{year}-08') / COUNT(*), 2) AS "Oran (%)"
FROM returns ret JOIN order_items oi ON oi.order_item_id = ret.order_item_id JOIN orders o ON o.order_id = oi.order_id
WHERE strftime('%Y-%m', ret.return_date) = '{year}-08';

-- Soru: En yüksek tutarda iade yapan 5 müşteri kim?
SELECT c.full_name AS "Müşteri", ROUND(SUM(ret.refund_amount), 2) AS "İade tutarı"
FROM returns ret JOIN order_items oi ON oi.order_item_id = ret.order_item_id
JOIN orders o ON o.order_id = oi.order_id JOIN customers c ON c.customer_id = o.customer_id
GROUP BY c.customer_id ORDER BY 2 DESC, 1 LIMIT 5;

-- Soru: Müşterilerimizin yüzde kaçı birden fazla sipariş vermiş?
SELECT ROUND(100.0 * SUM(adet > 1) / COUNT(*), 2) AS "Oran (%)"
FROM (SELECT c.customer_id, COUNT(o.order_id) AS adet
      FROM customers c LEFT JOIN orders o ON o.customer_id = c.customer_id AND o.status <> 'cancelled'
      WHERE c.is_deleted = 0 GROUP BY c.customer_id);

-- Soru: Hiç almayanlar da dahil müşteri başına ortalama kaç ürün satılmış?
SELECT ROUND(AVG(adet), 2) AS "Müşteri başına ürün adedi"
FROM (SELECT c.customer_id, COALESCE(SUM(s.quantity), 0) AS adet
      FROM customers c
      LEFT JOIN (SELECT o.customer_id, oi.quantity FROM orders o JOIN order_items oi ON oi.order_id = o.order_id
                 WHERE o.status <> 'cancelled') s ON s.customer_id = c.customer_id
      WHERE c.is_deleted = 0 GROUP BY c.customer_id);

-- Soru: İlk siparişini bu yıl veren kaç müşterimiz var?
SELECT COUNT(*) AS "Müşteri sayısı"
FROM (SELECT o.customer_id FROM orders o JOIN customers c ON c.customer_id = o.customer_id
      WHERE c.is_deleted = 0 AND o.status <> 'cancelled'
      GROUP BY o.customer_id HAVING strftime('%Y', MIN(o.order_ts), '+3 hours') = strftime('%Y', '{today}'));

-- Soru: Daha önce alışveriş yapıp son 90 gündür hiç sipariş vermeyen kaç müşteri var?
SELECT COUNT(*) AS "Müşteri sayısı"
FROM (SELECT o.customer_id FROM orders o JOIN customers c ON c.customer_id = o.customer_id
      WHERE c.is_deleted = 0 AND o.status <> 'cancelled'
      GROUP BY o.customer_id HAVING date(MAX(o.order_ts), '+3 hours') <= date('{today}', '-90 days'));

-- Soru: En sık sipariş veren 5 müşteri kim?
SELECT c.full_name AS "Müşteri", COUNT(*) AS "Sipariş sayısı"
FROM orders o JOIN customers c ON c.customer_id = o.customer_id
WHERE o.status <> 'cancelled'
GROUP BY c.customer_id ORDER BY 2 DESC, 1 LIMIT 5;

-- Soru: Üye olduğu ay içinde ilk siparişini veren kaç kişi var?
SELECT COUNT(*) AS "Müşteri sayısı"
FROM (SELECT c.signup_date, MIN(o.order_ts) AS ilk
      FROM customers c JOIN orders o ON o.customer_id = c.customer_id
      WHERE c.is_deleted = 0 AND o.status <> 'cancelled' GROUP BY c.customer_id)
WHERE strftime('%Y-%m', signup_date) = strftime('%Y-%m', ilk, '+3 hours');

-- Soru: Aynı gün içinde birden fazla sipariş veren kaç müşteri olmuş?
SELECT COUNT(DISTINCT customer_id) AS "Müşteri sayısı"
FROM (SELECT o.customer_id FROM orders o JOIN customers c ON c.customer_id = o.customer_id
      WHERE c.is_deleted = 0 AND o.status <> 'cancelled'
      GROUP BY o.customer_id, date(o.order_ts, '+3 hours') HAVING COUNT(*) > 1);

-- Soru: {year} yılında aylara göre yeni üye sayısı nedir?
SELECT strftime('%Y-%m', signup_date) AS "Ay", COUNT(*) AS "Yeni üye"
FROM customers
WHERE is_deleted = 0 AND strftime('%Y', signup_date) = '{year}'
GROUP BY 1 ORDER BY 1;

-- Soru: Her ana kategoride kaç aktif ürünümüz var?
WITH RECURSIVE agac(category_id, ana_id, ana) AS (
    SELECT category_id, category_id, name FROM categories WHERE parent_id IS NULL
    UNION ALL SELECT c.category_id, a.ana_id, a.ana FROM categories c JOIN agac a ON c.parent_id = a.category_id)
SELECT a.ana AS "Ana kategori", COUNT(p.product_id) AS "Aktif ürün sayısı"
FROM agac a LEFT JOIN products p ON p.category_id = a.category_id AND p.is_active = 1
GROUP BY a.ana_id ORDER BY 2 DESC, 1;

-- Soru: Her ana kategorinin en çok satan ürünü hangisi?
WITH RECURSIVE agac(category_id, ana_id, ana) AS (
    SELECT category_id, category_id, name FROM categories WHERE parent_id IS NULL
    UNION ALL SELECT c.category_id, a.ana_id, a.ana FROM categories c JOIN agac a ON c.parent_id = a.category_id),
satis AS (
    SELECT a.ana_id, a.ana, p.name AS urun, SUM(oi.quantity) AS adet,
        ROW_NUMBER() OVER (PARTITION BY a.ana_id ORDER BY SUM(oi.quantity) DESC, p.name) AS sira
    FROM orders o JOIN order_items oi ON oi.order_id = o.order_id
    JOIN products p ON p.product_id = oi.product_id JOIN agac a ON a.category_id = p.category_id
    WHERE o.status <> 'cancelled' GROUP BY a.ana_id, p.product_id)
SELECT ana AS "Ana kategori", urun AS "Ürün", adet AS "Satılan adet"
FROM satis WHERE sira = 1 ORDER BY 1;

-- Soru: En yüksek tutarlı siparişin içinde hangi ürünler vardı?
SELECT p.name AS "Ürün", oi.quantity AS "Adet", ROUND(oi.quantity * oi.unit_price - oi.discount_amount, 2) AS "Tutar"
FROM order_items oi JOIN products p ON p.product_id = oi.product_id
WHERE oi.order_id = (
    SELECT o.order_id FROM orders o JOIN order_items x ON x.order_id = o.order_id
    WHERE o.status <> 'cancelled' GROUP BY o.order_id
    ORDER BY SUM(x.quantity * x.unit_price - x.discount_amount) DESC, o.order_id LIMIT 1)
ORDER BY 3 DESC, 1;

-- Soru: Bu yıl tek bir adet bile satılmayan aktif ürünleri listele
SELECT p.name AS "Ürün"
FROM products p
WHERE p.is_active = 1 AND NOT EXISTS (
    SELECT 1 FROM order_items oi JOIN orders o ON o.order_id = oi.order_id
    WHERE oi.product_id = p.product_id AND o.status <> 'cancelled'
        AND strftime('%Y', o.order_ts, '+3 hours') = strftime('%Y', '{today}'))
ORDER BY 1;

-- Soru: {year} ikinci çeyrekte cirosu ilk çeyreğe göre en çok artan 5 ürün hangisi?
SELECT p.name AS "Ürün", ROUND(SUM(CASE WHEN o.ay BETWEEN '{year}-04' AND '{year}-06' THEN 1 ELSE -1 END
    * (oi.quantity * oi.unit_price - oi.discount_amount)), 2) AS "Ciro artışı"
FROM (SELECT order_id, strftime('%Y-%m', order_ts, '+3 hours') AS ay FROM orders WHERE status <> 'cancelled') o
JOIN order_items oi ON oi.order_id = o.order_id JOIN products p ON p.product_id = oi.product_id
WHERE o.ay BETWEEN '{year}-01' AND '{year}-06'
GROUP BY p.product_id ORDER BY 2 DESC, 1 LIMIT 5;

-- Soru: Cironun yüzde 80'i kaç üründen geliyor?
WITH urun AS (
    SELECT oi.product_id, SUM(oi.quantity * oi.unit_price - oi.discount_amount) AS ciro
    FROM orders o JOIN order_items oi ON oi.order_id = o.order_id
    WHERE o.status <> 'cancelled' GROUP BY 1),
sirali AS (
    SELECT ciro, SUM(ciro) OVER (ORDER BY ciro DESC, product_id) AS birikimli, SUM(ciro) OVER () AS toplam FROM urun)
SELECT COUNT(*) AS "Ürün sayısı"
FROM sirali WHERE birikimli - ciro < 0.8 * toplam;

-- Soru: Kategorilerin satış adedi ve ciro içindeki payı nedir?
SELECT c.name AS "Kategori", SUM(oi.quantity) AS "Satılan adet",
    ROUND(100.0 * SUM(oi.quantity * oi.unit_price - oi.discount_amount)
        / SUM(SUM(oi.quantity * oi.unit_price - oi.discount_amount)) OVER (), 2) AS "Ciro payı (%)"
FROM orders o JOIN order_items oi ON oi.order_id = o.order_id
JOIN products p ON p.product_id = oi.product_id JOIN categories c ON c.category_id = p.category_id
WHERE o.status <> 'cancelled'
GROUP BY c.category_id ORDER BY 3 DESC, 1;

-- Soru: {year} için sipariş sayısı, ciro ve ortalama sepeti ay ay yan yana göster
SELECT strftime('%Y-%m', o.order_ts, '+3 hours') AS "Ay", COUNT(DISTINCT o.order_id) AS "Sipariş sayısı",
    ROUND(SUM(oi.quantity * oi.unit_price - oi.discount_amount), 2) AS "Ciro",
    ROUND(SUM(oi.quantity * oi.unit_price - oi.discount_amount) / COUNT(DISTINCT o.order_id), 2) AS "Ortalama sepet"
FROM orders o JOIN order_items oi ON oi.order_id = o.order_id
WHERE o.status <> 'cancelled' AND strftime('%Y', o.order_ts, '+3 hours') = '{year}'
GROUP BY 1 ORDER BY 1;
