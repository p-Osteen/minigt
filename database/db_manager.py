import os
import re
import json
import shutil
import logging
import sys
from contextlib import contextmanager
from typing import Generator
from sqlalchemy import create_engine, text, inspect
from sqlalchemy.orm import sessionmaker, Session
from database.models import (
    Base, MiniGTProduct, PopRaceProduct,
    TarmacWorksProduct, Inno64Product, TrendsHobbyProduct,
    BRAND_MODELS, get_product_model
)

DB_DIR = os.path.dirname(os.path.abspath(__file__))
os.makedirs(DB_DIR, exist_ok=True)

DB_PATH = os.path.join(DB_DIR, "products.db")
JSON_PATH = os.path.join(DB_DIR, "products.json")

DATABASE_URL = f"sqlite:///{DB_PATH}"

# Thread-safe connection pool with WAL mode for better concurrency
engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False},
    execution_options={"isolation_level": "SERIALIZABLE"},
)

# Enable WAL mode for better concurrent read/write performance
with engine.connect() as conn:
    conn.execute(text("PRAGMA journal_mode=WAL"))
    conn.execute(text("PRAGMA synchronous=NORMAL"))
    conn.execute(text("PRAGMA cache_size=-64000"))  # 64MB cache
    conn.commit()

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

logger = logging.getLogger("db_manager")


def migrate_to_separate_tables() -> None:
    """Migrate unified products table into separate per-brand tables."""
    inspector = inspect(engine)
    table_names = inspector.get_table_names()
    
    # 1. Initialize the new tables if they don't exist
    Base.metadata.create_all(bind=engine)
    
    if "products" in table_names:
        logger.info("Found old 'products' table. Migrating data to brand-specific tables...")
        with get_db_session() as session:
            conn = session.connection()
            result = conn.execute(text("SELECT * FROM products"))
            columns = result.keys()
            rows = result.fetchall()
            
            migrated_count = 0
            for row in rows:
                p_dict = dict(zip(columns, row))
                toy_brand = p_dict.get("toy_brand", "MINI GT")
                model_cls = get_product_model(toy_brand)
                
                item_num = p_dict.get("item_number")
                existing = session.query(model_cls).filter(model_cls.item_number == item_num).first()
                if not existing:
                    new_item = model_cls(
                        item_number=item_num,
                        product_name=p_dict.get("product_name"),
                        brand=p_dict.get("brand"),
                        scale=p_dict.get("scale", "1:64"),
                        series=p_dict.get("series"),
                        sub_series=p_dict.get("sub_series") or "Regular",
                        images=p_dict.get("images"),
                        source=p_dict.get("source"),
                        release_year=p_dict.get("release_year"),
                        release_year_confidence=p_dict.get("release_year_confidence"),
                        status=p_dict.get("status"),
                        is_cancelled=bool(p_dict.get("is_cancelled", 0)),
                        toy_brand=toy_brand
                    )
                    session.add(new_item)
                    migrated_count += 1
            
            logger.info(f"Successfully migrated {migrated_count} records to brand tables.")
            
        # Drop the old products table
        logger.info("Dropping old 'products' table...")
        with engine.begin() as conn:
            conn.execute(text("DROP TABLE products"))
        logger.info("Old 'products' table dropped successfully.")


# MyMiniGT's former image server. Dropping these URLs lets the next crawl fill the gap.
DEAD_IMAGE_HOST = "easypanel.host"


def seed_from_json() -> None:
    """
    Fills empty brand tables from the committed JSON exports. products.db is not in
    git, so without this a scrape on a fresh clone would drop every model that its
    source no longer lists.
    """
    columns = {c.name for c in MiniGTProduct.__table__.columns}
    derived = {"manufacturer", "year"}
    for toy_brand, model_cls in BRAND_MODELS.items():
        path = brand_json_path(toy_brand)
        if not os.path.exists(path):
            continue
        with get_db_session() as session:
            if session.query(model_cls).first():
                continue
            with open(path, encoding="utf-8") as f:
                rows = json.load(f)
            for row in rows:
                extra = {k: v for k, v in row.items() if k not in columns | derived}
                fields = {k: v for k, v in row.items() if k in columns and k != "images"}
                product = model_cls(**fields, attributes=json.dumps(extra, ensure_ascii=False) if extra else None)
                product.set_images([u for u in row.get("images") or [] if DEAD_IMAGE_HOST not in u])
                session.add(product)
            logger.info(f"Seeded {len(rows)} {toy_brand} models from {os.path.basename(path)}")


def brand_json_path(toy_brand: str) -> str:
    slug = toy_brand.lower().replace(" ", "")
    return os.path.join(DB_DIR, f"products_{slug}.json")


def init_db() -> None:
    """Creates database tables and indexes if they do not exist, migrating columns if needed."""
    try:
        migrate_to_separate_tables()
        seed_from_json()
        logger.info("SQLite database tables and indexes initialized.")
    except Exception as e:
        logger.error(f"Failed to initialize database: {e}")
        raise


@contextmanager
def get_db_session() -> Generator[Session, None, None]:
    """Provide a transactional scope around a series of operations."""
    session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception as e:
        session.rollback()
        logger.error(f"Database session rolled back: {e}")
        raise
    finally:
        session.close()


def deduplicate_database() -> None:
    """
    Performs comprehensive deduplication across all brands (MINI GT, Pop Race,
    Tarmac Works, INNO64). Trends Hobby is skipped: it mirrors a curated list.
    Handles:
    - Base SKU matches (stripping prefixes like MGT, PR64-, IN64- and punctuation).
    - Slug / dummy SKUs vs real manufacturer SKUs.
    - Identical primary image and title duplicates across different scraped sources.
    - Suffix variants (-L vs -R for MINI GT).
    Preserves all rich metadata and images onto the winning record before deleting duplicates.
    """
    logger.info("Starting multi-brand database deduplication process...")
    try:
        from database.classify import is_cancelled_product
        from database.models import BRAND_MODELS
        from collections import defaultdict

        def clean_sku(s: str) -> str:
            if not s: return ""
            return re.sub(r'[\s\-_]', '', s.upper())

        def base_sku(s: str) -> str:
            cs = clean_sku(s)
            cs = re.sub(r'^(TH|PR64|PR|TW|IN64|IN|MGT)', '', cs)
            return cs

        def canonical_code(s: str) -> str:
            """One code per MINI GT model: S0012 = MGTS0012, MGT00024L/R = MGT00024, KHMG0014 = KHMG014."""
            cs = clean_sku(s)
            # Qube Cars: the official site moved from QZ00101 to 001QZ00101
            cs = re.sub(r'^\d{3}(QZ\d{5})$', r'\1', cs)
            cs = re.sub(r'^S(\d{4})$', r'MGTS\1', cs)
            cs = re.sub(r'^MGT0(\d{5})', r'MGT\1', cs)
            cs = re.sub(r'^KHMG1(0\d{2})$', r'KHC0\1', cs)  # Kaido customs were renumbered
            cs = re.sub(r'^KHMG0(\d{3})$', r'KHMG\1', cs)
            return re.sub(r'^(MGT\d{5}|KHMG\d{3})[A-Z]\w*$', r'\1', cs)

        def is_not_a_model(p, brand: str) -> bool:
            """Rows that never were a model car: placeholders, merchandise, misread cells."""
            name = re.sub(r'\s+', ' ', p.product_name or '').strip()
            if re.fullmatch(r'(bbr\w+ )?(not presented|cancelled (model|set)|[rl]hd)', name, re.I):
                return True
            code = p.item_number
            if brand == "MINI GT":
                return not re.search(r'\d', code)
            if code.startswith('MY64') or 'product#' in name.lower():
                return True
            # Line overviews ("T64S-001 Schuco - Volkswagen T3") list castings, not models
            if brand == "Tarmac Works" and p.source == "fandom" and re.fullmatch(r'T\d\d[A-Z]{0,2}\d{3}', code):
                return True
            if brand == "Tarmac Works" and p.source == "shopify" and not re.match(r'(T\d\d|JC64|IXCF)', code):
                product_type = json.loads(p.attributes or '{}').get("product_type", "")
                return product_type != "1/64 Diecast" or bool(re.search(r'bundle|membership|bag charm', name, re.I))
            return False

        def title_overlap(t1: str, t2: str) -> float:
            """Share of the shorter title's words that the other title also has."""
            w1, w2 = set(t1.split()), set(t2.split())
            return len(w1 & w2) / min(len(w1), len(w2)) if w1 and w2 else 0.0

        def normalize_title(name: str) -> str:
            if not name: return ""
            s = name.lower()
            s = s.replace('’', "'").replace('‘', "'").replace('“', '"').replace('”', '"')
            s = re.sub(r'[\u2010-\u2015\-–—_]', ' ', s)
            s = re.sub(r'\blemans\b', 'le mans', s)
            s = re.sub(r'\b1\s*[/:]\s*64\b', ' ', s)
            s = re.sub(r'^(mini\s*gt|pop\s*race|tarmac\s*works|inno64|trends\s*hobby)\s+', '', s)
            s = re.sub(r'\bpick\s*up\b', 'pickup', s)
            s = re.sub(r'\brauh\s*welt\s*begriff\b', 'rwb', s)
            s = re.sub(r'(\d+)([a-zA-Z]+)', r'\1 \2', s)
            s = re.sub(r'([a-zA-Z]+)(\d+)', r'\1 \2', s)
            s = re.sub(r'[^a-z0-9\s]', ' ', s)
            stop = {'diecast', 'model', 'car', 'scale', 'edition', 'special', 'version', 'ver', 'the', 'w', 'pre', 'order', 'preorder'}
            tokens = [t for t in s.split() if t not in stop]
            return ' '.join(tokens)

        def get_primary_img(p) -> str:
            imgs = p.image_list
            if not imgs: return ""
            u = imgs[0].split('?')[0].split('#')[0]
            u = re.sub(r'/revision/.*$', '', u)
            u = re.sub(r'[-_]\d+x\d+(\.[a-zA-Z]+)$', r'\1', u)
            u = re.sub(r'_(pico|icon|thumb|small|compact|medium|large|grande|original|\d+x\d*|\d*x\d+)(\.[a-zA-Z]+)$', r'\2', u)
            fn = u.split('/')[-1].lower()
            if len(fn) < 6 or fn.startswith('placeholder') or fn == 'latest':
                return ""
            return fn

        def is_slug_or_dummy_sku(sku: str, brand: str) -> bool:
            sku = sku.upper()
            if brand == "INNO64":
                if sku.startswith("DSC") or sku in ("A90MG", "MAGGTDRAWINPRO", "F40LBWHITE02"):
                    return True
            return False

        def sku_quality_score(sku: str, brand: str) -> int:
            if not sku: return 0
            sku = sku.strip()
            score = 100
            if brand == "INNO64":
                if re.match(r'^IN64-?[A-Z0-9]+', sku):
                    score += 50
                if sku.startswith("DSC") or "X1080" in sku:
                    score -= 60
            elif brand == "MINI GT":
                if sku.startswith("MGTS"):
                    score += 30
                elif sku.startswith("MGT"):
                    score += 20
                elif sku.startswith("KHC"):
                    score += 30
                elif sku.startswith(("KHMG", "QZ")):
                    score += 20
            elif brand == "Pop Race":
                if re.match(r'^PR64\d{4,}$', sku):
                    score += 50
                elif sku.startswith("PR64"):
                    score += 30
                elif sku.startswith("S") and len(sku) <= 6:
                    score -= 30
            return score

        def check_duplicate(p1, p2, brand_name: str):
            s1 = (p1.scale or "1:64").strip().replace("N/A", "1:64")
            s2 = (p2.scale or "1:64").strip().replace("N/A", "1:64")
            if s1 != s2:
                return False, None
            if (p1.item_number.startswith('T64') and p2.item_number.startswith('T43')) or \
               (p1.item_number.startswith('T43') and p2.item_number.startswith('T64')):
                return False, None

            t1 = normalize_title(p1.product_name)
            t2 = normalize_title(p2.product_name)

            if ('kids' in t1 and 'kids' not in t2) or ('kids' in t2 and 'kids' not in t1):
                return False, None

            bs1 = base_sku(p1.item_number)
            bs2 = base_sku(p2.item_number)
            img1 = get_primary_img(p1)
            img2 = get_primary_img(p2)

            # Condition 1: Same base SKU
            if bs1 and bs2 and bs1 == bs2 and len(bs1) >= 4 and not bs1.startswith('164'):
                if t1 == t2 or p1.brand == p2.brand or t1 in t2 or t2 in t1:
                    return True, f"Base SKU match: '{bs1}'"

            # Condition 2: Same primary image. The titles must match too: wikis and shops
            # reuse one photo (event logos, colour line-ups) for different models.
            if img1 and img1 == img2 and t1 == t2:
                return True, f"Identical Image & Title: '{t1[:30]}'"

            # Condition 3: One is a slug/dummy SKU and other is real SKU with matching title
            is_dummy1 = is_slug_or_dummy_sku(p1.item_number, brand_name)
            is_dummy2 = is_slug_or_dummy_sku(p2.item_number, brand_name)
            if (is_dummy1 or is_dummy2) and not (is_dummy1 and is_dummy2):
                if t1 and t2 and (t1 == t2 or (t1 in t2 and len(t1) >= 15) or (t2 in t1 and len(t2) >= 15)):
                    return True, f"Slug/Dummy SKU with matching Title: '{t1[:30]}'"

            # Condition 4: MINI GT MGT prefix match & L/R
            if brand_name == "MINI GT":
                c1, c2 = clean_sku(p1.item_number), clean_sku(p2.item_number)
                if (c1 == 'MGT' + c2 or c2 == 'MGT' + c1) and (t1 == t2 or t1 in t2 or t2 in t1):
                    return True, f"MINI GT Prefix match: '{c1}' vs '{c2}'"
                # Same number but no word in common means one source recycled the number
                if canonical_code(p1.item_number) == canonical_code(p2.item_number):
                    # L/R only marks the steering side; other suffixes (LB★Store code, SP,
                    # BL2...) may be a different livery, so those need a matching title
                    steering = re.fullmatch(r'\w+?\d[LR]?', c1) and re.fullmatch(r'\w+?\d[LR]?', c2)
                    if c1.startswith(('S', 'MGTS')) or title_overlap(t1, t2) >= (0.2 if steering else 0.7):
                        return True, f"MINI GT code variants: '{c1}' vs '{c2}'"
                # MyMiniGT only has the first part of a Qube Cars number (QZ012 = 012QZ00702)
                for short, full in ((c1, c2), (c2, c1)):
                    if re.fullmatch(r'QZ\d{3}', short) and full.startswith(short[2:] + 'QZ'):
                        return True, f"Qube Cars number: '{short}' vs '{full}'"
                m1 = re.match(r"^([A-Z0-9]+?)[\s-]*([RL])$", p1.item_number.strip().upper())
                m2 = re.match(r"^([A-Z0-9]+?)[\s-]*([RL])$", p2.item_number.strip().upper())
                if m1 and m2 and m1.group(1) == m2.group(1):
                    return True, f"MINI GT L/R Base Code: '{m1.group(1)}'"

            same_words = len(t1.split()) >= 2 and set(t1.split()) == set(t2.split())

            # The Pop Race wiki lists older models under an S-code (S1301) and a PR64 code,
            # and occasionally drops the leading zero (PR64282 vs PR640282).
            if brand_name == "Pop Race":
                c1, c2 = clean_sku(p1.item_number), clean_sku(p2.item_number)
                n1 = "PR64" + c1[4:].zfill(4) if re.match(r'^PR64\d{1,3}$', c1) else c1
                n2 = "PR64" + c2[4:].zfill(4) if re.match(r'^PR64\d{1,3}$', c2) else c2
                if n1 == n2 and c1 != c2:
                    return True, f"Pop Race zero-pad variant: '{c1}' vs '{c2}'"
                if same_words and bool(re.match(r'S\d', p1.item_number)) != bool(re.match(r'S\d', p2.item_number)):
                    return True, f"Pop Race S-code vs model number: '{t1[:30]}'"

            # Tarmac sells some models a second time as an "-ST" pack
            if brand_name == "Tarmac Works":
                c1, c2 = clean_sku(p1.item_number), clean_sku(p2.item_number)
                if (c1 + 'ST' == c2 or c2 + 'ST' == c1) and title_overlap(t1, t2) >= 0.6:
                    return True, f"Tarmac ST pack: '{c1}' vs '{c2}'"

            # INNO64 models without a SKU in the shop are keyed by their page address
            if brand_name == "INNO64" and same_words:
                if any(len(clean_sku(p.item_number)) > 20 and not p.item_number.startswith('IN') for p in (p1, p2)):
                    return True, f"INNO64 page address vs code: '{t1[:30]}'"

            # Shops mistype codes; the same title under another source's code is the same model
            if same_words and len(t1.split()) >= 4 and 'retailer' in (p1.source, p2.source) and p1.source != p2.source:
                return True, f"Retailer title: '{t1[:30]}'"

            return False, None

        total_deleted = 0
        prio_map = {"official": 1, "shopify": 2, "myminigt": 3, "fandom": 4, "diecastsociety": 5, "retailer": 9}

        with get_db_session() as session:
            for brand_name, model_cls in BRAND_MODELS.items():
                if brand_name == "Trends Hobby":
                    continue  # mirrors a curated list, see crawler/brand_trendshobby.py

                for p in session.query(model_cls).all():
                    if is_not_a_model(p, brand_name):
                        logger.info(f"Removing non-model row from {brand_name}: {p.item_number} ({p.product_name!r})")
                        session.delete(p)
                session.flush()

                products = session.query(model_cls).all()
                if not products:
                    continue

                parent = {p.item_number: p.item_number for p in products}
                prod_map = {p.item_number: p for p in products}

                def find(x):
                    if parent[x] != x:
                        parent[x] = find(parent[x])
                    return parent[x]

                def union(x, y):
                    rx, ry = find(x), find(y)
                    if rx != ry:
                        parent[rx] = ry

                candidates = set()
                by_bs = defaultdict(list)
                by_img = defaultdict(list)
                by_title = defaultdict(list)
                by_mgt_base = defaultdict(list)
                by_canonical = defaultdict(list)

                for p in products:
                    bs = base_sku(p.item_number)
                    if bs and len(bs) >= 4 and not bs.startswith('164'):
                        by_bs[bs].append(p.item_number)
                    img = get_primary_img(p)
                    if img:
                        by_img[img].append(p.item_number)
                    t = normalize_title(p.product_name)
                    if len(t) >= 6:
                        by_title[' '.join(sorted(set(t.split())))].append(p.item_number)
                    if brand_name == "Tarmac Works":
                        by_canonical[re.sub(r'ST$', '', clean_sku(p.item_number))].append(p.item_number)
                    if brand_name == "Pop Race":
                        pc = clean_sku(p.item_number)
                        if re.match(r'^PR64\d{1,4}$', pc):
                            by_canonical["PR64" + pc[4:].zfill(4)].append(p.item_number)
                    if brand_name == "MINI GT":
                        by_canonical[canonical_code(p.item_number)].append(p.item_number)
                        qube = re.match(r'QZ(\d{3})$|(\d{3})QZ', clean_sku(p.item_number))
                        if qube:
                            by_canonical['QUBE' + (qube.group(1) or qube.group(2))].append(p.item_number)
                        m = re.match(r"^([A-Z0-9]+?)[\s-]*([RL])$", p.item_number.strip().upper())
                        if m and m.group(1) and m.group(1)[-1].isdigit():
                            by_mgt_base[m.group(1)].append(p.item_number)

                for lst in by_bs.values():
                    for i in range(len(lst)):
                        for j in range(i+1, len(lst)): candidates.add((lst[i], lst[j]))
                for lst in by_img.values():
                    for i in range(len(lst)):
                        for j in range(i+1, len(lst)): candidates.add((lst[i], lst[j]))
                for lst in by_title.values():
                    for i in range(len(lst)):
                        for j in range(i+1, len(lst)): candidates.add((lst[i], lst[j]))
                for lst in by_mgt_base.values():
                    for i in range(len(lst)):
                        for j in range(i+1, len(lst)): candidates.add((lst[i], lst[j]))

                for lst in by_canonical.values():
                    for i in range(len(lst)):
                        for j in range(i+1, len(lst)): candidates.add((lst[i], lst[j]))

                for itm1, itm2 in candidates:
                    p1, p2 = prod_map[itm1], prod_map[itm2]
                    is_dup, reason = check_duplicate(p1, p2, brand_name)
                    if is_dup:
                        logger.info(f"Merging {brand_name} {itm1} + {itm2}: {reason}")
                        union(itm1, itm2)

                EXPLICIT_MERGES = {
                    "MINI GT": [('MGT00000', 'QZ000')],  # Qube Cars article 000 once read as an MGT number
                    "Tarmac Works": [
                        ('T64073RE', 'T64R073RE'),      # retailer dropped R in ROAD64 code
                        ('T64074WH', 'T64R074WHST'),    # retailer dropped R in ROAD64 code
                        ('T64GTL052SL', 'T64TL052SL'),  # retailer added G prefix
                    ],
                    "INNO64": [
                        ('IN62R32JPPC', 'IN64R32JPPC'),  # typo in the shop
                        ('IN64350ZTSTTSTOS1', 'IN64350ZTSTTSTOS'),
                        ('IN64S200JSMAOU', 'IN64S2000JSMAOU'),  # typo in DiecastSociety post
                    ],
                }
                if brand_name in EXPLICIT_MERGES:
                    for s1, s2 in EXPLICIT_MERGES[brand_name]:
                        if s1 in prod_map and s2 in prod_map:
                            union(s1, s2)

                clusters = defaultdict(list)
                for itm in parent:
                    root = find(itm)
                    clusters[root].append(prod_map[itm])

                dup_clusters = {k: v for k, v in clusters.items() if len(v) > 1}
                brand_deleted = 0

                for root, group_list in dup_clusters.items():
                    # Sort to find the winner
                    group_list.sort(key=lambda p: (
                        0 if p.source == "retailer" else 1,
                        sku_quality_score(p.item_number, brand_name),
                        # MINI GT's own site has the authoritative name and photos
                        1 if brand_name == "MINI GT" and p.source == "official" else 0,
                        1 if p.release_year else 0,
                        len(p.image_list),
                        -prio_map.get((p.source or "").lower(), 9),
                        -len(p.item_number)
                    ), reverse=True)

                    winner = group_list[0]
                    losers = group_list[1:]

                    # 1. Merge release year
                    if winner.release_year is None:
                        yr_rec = next((p for p in losers if p.release_year is not None), None)
                        if yr_rec:
                            winner.release_year = yr_rec.release_year
                            winner.release_year_confidence = yr_rec.release_year_confidence

                    # A re-listed model is only new if every duplicate of it is new
                    attrs = json.loads(winner.attributes) if winner.attributes else {}
                    if "date_added" in attrs and any(
                        "date_added" not in (l.attributes or "") for l in losers
                    ):
                        del attrs["date_added"]
                        winner.attributes = json.dumps(attrs, ensure_ascii=False)

                    # 2. Merge images (combine unique images)
                    winner_imgs = list(winner.image_list)
                    seen_imgs = set(winner_imgs)
                    for l in losers:
                        for img in l.image_list:
                            if img and img not in seen_imgs:
                                winner_imgs.append(img)
                                seen_imgs.add(img)
                    winner.set_images(winner_imgs)

                    # 3. Merge status
                    spec_status = next((p.status for p in losers if p.status and p.status.lower() not in ("released", "none")), None)
                    if spec_status and (not winner.status or winner.status.lower() == "released"):
                        winner.status = spec_status

                    # 4. Check cancellation
                    has_cancelled = any(is_cancelled_product(p.product_name, p.series, p.status) for p in group_list)
                    if has_cancelled:
                        winner.is_cancelled = True
                        if winner.toy_brand not in ("MINI GT", "Pop Race"):
                            if not winner.status or winner.status.lower() == "released":
                                winner.status = "Cancelled"

                    # Pop Race 3-digit codes should be normalized to 4-digit canonical form
                    if brand_name == "Pop Race" and re.match(r'^PR64\d{1,3}$', clean_sku(winner.item_number)):
                        norm_pr = "PR64" + clean_sku(winner.item_number)[4:].zfill(4)
                        if norm_pr not in prod_map:
                            winner.item_number = norm_pr

                    for loser in losers:
                        session.delete(loser)
                        brand_deleted += 1

                # Clean up titles, typos, and (Copy) across all products of this brand
                for p in products:
                    if p in session.deleted:
                        continue
                    if p.product_name:
                        new_name = re.sub(r'\s+', ' ', p.product_name)
                        new_name = re.sub(r'^KH[C\u0421]\d{4}\s+', '', new_name)  # code repeated in the name
                        new_name = new_name.replace('[[', '').replace(']]', '').strip(' -–')
                        # A misprint on the official site: every other source says MGT00108
                        if p.item_number == 'MGT000108R':
                            p.item_number = 'MGT00108'
                        # Keep Pop Race 3-digit PR64 codes padded to 4 digits when no collision exists
                        if brand_name == "Pop Race" and p.item_number in prod_map and re.match(r'^PR64\d{1,3}$', clean_sku(p.item_number)):
                            norm_pr = "PR64" + clean_sku(p.item_number)[4:].zfill(4)
                            if norm_pr not in prod_map and not session.query(model_cls).filter(model_cls.item_number == norm_pr).first():
                                p.item_number = norm_pr
                        new_name = re.sub(r'\s*\(Copy\)\s*', '', new_name, flags=re.IGNORECASE)
                        new_name = re.sub(r'\bSliver\b', 'Silver', new_name, flags=re.IGNORECASE)
                        new_name = re.sub(r'\bHurancan\b', 'Huracan', new_name, flags=re.IGNORECASE)
                        new_name = re.sub(r'\bWeissech\b', 'Weissach', new_name, flags=re.IGNORECASE)
                        p.product_name = new_name.strip()

                total_deleted += brand_deleted
                if brand_deleted > 0:
                    logger.info(f"Deduplicated {brand_name}: Removed {brand_deleted} duplicate records.")

            session.commit()
        logger.info(f"Database deduplication complete. Total records removed across all brands: {total_deleted}")
    except Exception as e:
        logger.error(f"Error during database deduplication: {e}")


def write_catalog(path: str, data: list) -> None:
    """
    Writes one product per line: small to download, still readable in git diffs.
    Refuses to replace a published catalog with an empty one.
    """
    if not data and os.path.exists(path) and os.path.getsize(path) > 10:
        logger.error(f"No products for {os.path.basename(path)}; keeping the existing file.")
        return
    lines = ",\n".join(json.dumps(d, ensure_ascii=False, separators=(",", ":")) for d in data)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(f"[\n{lines}\n]\n" if data else "[]\n")


def sync_to_json() -> None:
    """Dumps SQLite records to brand-specific products JSON files."""
    try:
        deduplicate_database()
        
        minigt_data = []
        poprace_data = []
        tarmacworks_data = []
        inno64_data = []
        trendshobby_data = []
        
        with get_db_session() as session:
            minigt_prods = session.query(MiniGTProduct).all()
            poprace_prods = session.query(PopRaceProduct).all()
            tarmacworks_prods = session.query(TarmacWorksProduct).all()
            inno64_prods = session.query(Inno64Product).all()
            trendshobby_prods = session.query(TrendsHobbyProduct).all()
            
            # 1. Classification
            from database.classify import get_manufacturers, classify_product
            
            for p in minigt_prods:
                d = p.to_dict()
                m_primary, m_list = get_manufacturers(p.product_name, p.brand, p.series or "Regular")
                d["manufacturer"] = m_primary
                # Normalize N/A or missing scale to 1:64
                if not d.get("scale") or d["scale"] in ("N/A", "n/a", ""):
                    d["scale"] = "1:64"
                d["year"] = str(p.release_year) if p.release_year else None
                d = classify_product(d, p.toy_brand)
                minigt_data.append(d)
                
            for p in poprace_prods:
                d = p.to_dict()
                m_primary, m_list = get_manufacturers(p.product_name, p.brand, p.series or "Regular")
                d["manufacturer"] = m_primary
                d["year"] = str(p.release_year) if p.release_year else None
                d = classify_product(d, p.toy_brand)
                poprace_data.append(d)

            for p in tarmacworks_prods:
                d = p.to_dict()
                m_primary, m_list = get_manufacturers(p.product_name, p.brand, p.series or "Regular")
                d["manufacturer"] = m_primary
                d["year"] = str(p.release_year) if p.release_year else None
                d = classify_product(d, p.toy_brand)
                tarmacworks_data.append(d)

            for p in inno64_prods:
                d = p.to_dict()
                m_primary, m_list = get_manufacturers(p.product_name, p.brand, p.series or "Regular")
                d["manufacturer"] = m_primary
                d["year"] = str(p.release_year) if p.release_year else None
                d = classify_product(d, p.toy_brand)
                inno64_data.append(d)

            for p in trendshobby_prods:
                d = p.to_dict()
                m_primary, m_list = get_manufacturers(p.product_name, p.brand, p.series or "Regular")
                d["manufacturer"] = m_primary
                d["year"] = str(p.release_year) if p.release_year else None
                d = classify_product(d, p.toy_brand)
                trendshobby_data.append(d)
            
            # 2. Sorting
            # MINI GT sorting (existing custom sort_key logic)
            def is_abnormal(item: str) -> bool:
                if not item:
                    return True
                if "OEM" in item.upper():
                    return False
                if not any(c.isdigit() for c in item):
                    return True
                if len(item) > 15:
                    return True
                return False

            def minigt_sort_key(p_dict):
                item = (p_dict["item_number"] or "").strip()
                if is_abnormal(item):
                    return (5, item, 0, "")
                if "OEM" in item.upper():
                    match = re.match(r"^(\d+)?OEM([A-Z0-9]+)?$", item, re.IGNORECASE)
                    if match:
                        yy, nn = match.groups()
                        yy_num = int(yy) if yy and yy.isdigit() else 0
                        nn_str = nn if nn else ""
                        nn_num = int(nn_str) if nn_str and nn_str.isdigit() else 999999
                        return (3, yy_num, nn_num, nn_str)
                    else:
                        return (3, 0, 999999, item)
                match = re.match(r"^([a-zA-Z]+)(\d+)", item)
                if not match:
                    return (4, item, 0, "")
                prefix, num_str = match.groups()
                num = int(num_str)
                prefix_upper = prefix.upper()
                if prefix_upper == "MGT":
                    return (1, num, 0, "")
                if prefix_upper == "KHMG":
                    return (2, num, 0, "")
                return (4, prefix_upper, num, "")

            minigt_data.sort(key=minigt_sort_key)
            
            # Helper for natural alphanumeric sorting (PR640002 before PR640010, T64-001 before T64-010)
            def natural_sort_key(s: str):
                return [int(text) if text.isdigit() else text.lower() for text in re.split(r'(\d+)', s or "")]

            # All non-MINI GT brands: oldest release date / model number / SKU first
            def brand_oldest_first_sort_key(p_dict):
                year_val = p_dict.get("release_year") or p_dict.get("year")
                try:
                    y = int(year_val) if year_val else 0
                except (ValueError, TypeError):
                    y = 0
                if y > 1900:
                    return (0, y, natural_sort_key(p_dict.get("item_number", "")))
                return (1, 9999, natural_sort_key(p_dict.get("item_number", "")))
                
            poprace_data.sort(key=brand_oldest_first_sort_key)
            tarmacworks_data.sort(key=brand_oldest_first_sort_key)
            inno64_data.sort(key=brand_oldest_first_sort_key)
            trendshobby_data.sort(key=brand_oldest_first_sort_key)
            
        # Write files
        minigt_path = os.path.join(DB_DIR, "products_minigt.json")
        poprace_path = os.path.join(DB_DIR, "products_poprace.json")
        tarmacworks_path = os.path.join(DB_DIR, "products_tarmacworks.json")
        inno64_path = os.path.join(DB_DIR, "products_inno64.json")
        trendshobby_path = os.path.join(DB_DIR, "products_trendshobby.json")
        
        for path, data in (
            (minigt_path, minigt_data),
            (poprace_path, poprace_data),
            (tarmacworks_path, tarmacworks_data),
            (inno64_path, inno64_data),
            (trendshobby_path, trendshobby_data),
            (JSON_PATH, minigt_data),  # Compatibility backup
        ):
            write_catalog(path, data)

        logger.info(
            f"Synchronized brand JSONs: MINI GT ({len(minigt_data)}), "
            f"Pop Race ({len(poprace_data)}), "
            f"Tarmac Works ({len(tarmacworks_data)}), INNO64 ({len(inno64_data)}), "
            f"Trends Hobby ({len(trendshobby_data)})"
        )
    except Exception as e:
        logger.error(f"Failed to synchronize database to JSON: {e}")


def rebuild_db_indexes() -> None:
    """Executes SQL REINDEX on the database to optimize index lookups."""
    try:
        with engine.connect() as conn:
            conn.execute(text("REINDEX"))
            conn.commit()
        logger.info("SQLite database indexes rebuilt successfully.")
        print("[SUCCESS] Database indexes rebuilt successfully.")
    except Exception as e:
        logger.error(f"Failed to rebuild indexes: {e}")
        print(f"[ERROR] Failed to rebuild indexes: {e}")


def purge_d_prefix_products() -> int:
    """
    Deletes all products whose item_number starts with 'D' (case-insensitive).
    Also regenerates products.json after purge.
    Returns the number of records deleted.
    """
    deleted_count = 0
    try:
        with get_db_session() as session:
            # Find all D-prefix products
            all_products = session.query(MiniGTProduct).all()
            d_items = [p for p in all_products if re.match(r'^D', p.item_number, re.IGNORECASE)]

            if not d_items:
                print("[INFO] No D-prefix products found in database.")
                return 0

            print(f"\n--- D-prefix Products Found ({len(d_items)}) ---")
            for p in d_items:
                print(f"  - {p.item_number}: {p.product_name}")
                session.delete(p)
                deleted_count += 1

        print(f"\n[SUCCESS] Deleted {deleted_count} D-prefix product(s).")

        # Regenerate JSON
        sync_to_json()
        print("[SUCCESS] products.json regenerated.")
        return deleted_count

    except Exception as e:
        logger.error(f"Failed to purge D-prefix products: {e}")
        print(f"[ERROR] Purge failed: {e}")
        return 0


def clear_all_data() -> None:
    """
    Completely removes database, caches, logs, and metadata files
    so the database can be built from scratch.
    """
    print("\n--- Clearing All Local Catalog Data ---")

    # Release database engine lock
    global engine
    try:
        engine.dispose()
    except Exception as e:
        logger.error(f"Failed to dispose engine: {e}")

    # Safely close all log handlers to release lock on crawler.log
    for logger_name in [None, "crawler", "db_manager"]:
        lg = logging.getLogger(logger_name)
        for handler in list(lg.handlers):
            try:
                handler.close()
                lg.removeHandler(handler)
            except Exception:
                pass

    # 1. Delete SQLite file
    if os.path.exists(DB_PATH):
        try:
            os.remove(DB_PATH)
            print("[x] Removed SQLite database products.db")
        except Exception as e:
            print(f"[ERROR] Failed to remove products.db: {e}")

    # 2. Delete JSON files
    json_files = [
        JSON_PATH,
        os.path.join(DB_DIR, "products_minigt.json"),
        os.path.join(DB_DIR, "products_poprace.json"),
        os.path.join(DB_DIR, "products_tarmacworks.json"),
        os.path.join(DB_DIR, "products_inno64.json"),
        os.path.join(DB_DIR, "products_trendshobby.json")
    ]
    for jp in json_files:
        if os.path.exists(jp):
            try:
                os.remove(jp)
                print(f"[x] Removed JSON database {os.path.basename(jp)}")
            except Exception as e:
                print(f"[ERROR] Failed to remove {os.path.basename(jp)}: {e}")

    # 3. Delete folders: images/, cache/, logs/, exports/
    workspace_root = os.path.dirname(DB_DIR)
    folders_to_delete = ["images", "cache", "logs", "exports"]

    for folder in folders_to_delete:
        path = os.path.join(workspace_root, folder)
        if os.path.exists(path):
            try:
                shutil.rmtree(path)
                print(f"[x] Removed folder: {folder}/")
            except Exception as e:
                print(f"[ERROR] Failed to remove folder {folder}/: {e}")

    # Re-create empty directory structure
    for folder in ["cache", "logs", "exports"]:
        os.makedirs(os.path.join(workspace_root, folder), exist_ok=True)
    os.makedirs(DB_DIR, exist_ok=True)

    # Re-setup logging
    root_logger = logging.getLogger()
    for h in list(root_logger.handlers):
        root_logger.removeHandler(h)
    try:
        fh = logging.FileHandler(os.path.join(workspace_root, "logs", "crawler.log"), encoding="utf-8")
        sh = logging.StreamHandler(sys.stdout)
        formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
        fh.setFormatter(formatter)
        sh.setFormatter(formatter)
        root_logger.addHandler(fh)
        root_logger.addHandler(sh)
        root_logger.setLevel(logging.INFO)
    except Exception:
        pass

    # Re-initialize database with fresh engine
    engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
    with engine.connect() as conn:
        conn.execute(text("PRAGMA journal_mode=WAL"))
        conn.commit()
    SessionLocal.configure(bind=engine)
    init_db()
    print("[SUCCESS] All local data cleared and database re-initialized.")


def clear_brand_data(toy_brand: str) -> None:
    """
    Clears all records for a specific toy brand from its SQLite table,
    resets its crawler state, and regenerates the corresponding JSON export.
    """
    model_cls = get_product_model(toy_brand)
    print(f"\n--- Clearing Local Catalog Data for {toy_brand} ---")
    try:
        with get_db_session() as session:
            # Delete all rows from this brand's table
            deleted_count = session.query(model_cls).delete()
            logger.info(f"Cleared {deleted_count} records from {model_cls.__tablename__} table.")
            print(f"[x] Removed {deleted_count} records from database.")
        
        # Also clean crawler state crawled_urls for this brand
        workspace_root = os.path.dirname(DB_DIR)
        state_path = os.path.join(workspace_root, "cache", "crawler_state.json")
        if os.path.exists(state_path):
            try:
                with open(state_path, "r", encoding="utf-8") as f:
                    state = json.load(f)
                patterns = {
                    "MINI GT": ["minigt.tsm-models.com", "myminigt.com", "minigt.fandom.com"],
                    "Pop Race": ["pop-race.fandom.com", "diecastsociety.com"],
                    "Tarmac Works": ["tarmacworks.fandom.com", "tarmacworks.com"],
                    "INNO64": ["inno-models.com", "inno64.fandom.com"],
                    "Trends Hobby": ["p-osteen.github.io/trends-hobby"]
                }
                brand_pats = patterns.get(toy_brand, [])
                crawled = state.get("crawled_urls", [])
                state["crawled_urls"] = [
                    u for u in crawled if not any(p in u for p in brand_pats)
                ]
                pending = state.get("pending_urls", [])
                state["pending_urls"] = [
                    t for t in pending if t.get("brand") != toy_brand
                ]
                with open(state_path, "w", encoding="utf-8") as f:
                    json.dump(state, f, indent=2)
                logger.info(f"Cleared crawler state cached URLs for {toy_brand}.")
            except Exception as e:
                logger.error(f"Failed to clear crawler state for {toy_brand}: {e}")
        
        # Regenerate JSON files (sync never empties a catalog on its own)
        with open(brand_json_path(toy_brand), "w", encoding="utf-8") as f:
            f.write("[]\n")
        sync_to_json()
        print(f"[SUCCESS] JSON catalog for {toy_brand} regenerated.")
    except Exception as e:
        logger.error(f"Failed to clear data for {toy_brand}: {e}")
        print(f"[ERROR] Clear failed: {e}")
