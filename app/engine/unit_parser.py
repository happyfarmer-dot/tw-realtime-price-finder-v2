from __future__ import annotations

import re
import unicodedata
from typing import Optional

from app.models import UnitSpec, UnitType

# 干擾字詞（若使用者未主動搜尋該字詞，則自動剔除）
NOISE_KEYWORDS: tuple[str, ...] = (
    "二手",
    "空盒",
    "空瓶",
    "空罐",
    "代購費",
    "代買費",
    "加價購",
    "加購價",
    "加購",
    "配件",
    "零件",
    "試用包",
    "體驗包",
    "試喝包",
    "贈品",
    "非賣品",
    "補差價",
    "運費專拍",
    "折價券",
    "優惠券",
    "禮券",
    "即享券",
    "電子票券",
    "電子券",
    "兌換券",
    "提貨券",
    "商品券",
    "空箱",
    "模型",
    "扭蛋",
    "公仔",
    "吊飾",
    "貼紙",
)

# 常見器具字尾（避免搜尋「豆漿」卻出現「豆漿機」「豆漿濾網」等非消耗品）
APPLIANCE_SUFFIXES: tuple[str, ...] = ("機", "壺", "鍋", "濾網", "杯", "蓋", "刷", "架")

# 台灣常見採買詞彙同義擴充表
SYNONYM_GROUPS: tuple[tuple[str, ...], ...] = (
    ("無糖", "無加糖", "無添糖", "無蔗糖"),
    ("豆漿", "豆奶", "濃豆漿", "濃豆奶"),
    ("鮮奶", "鮮乳", "牛乳"),
    ("衛生紙", "抽取衛生紙", "抽取式衛生紙", "捲筒衛生紙"),
    ("雞胸肉", "雞胸", "舒肥雞", "舒肥胸"),
    ("氣泡水", "氣泡飲"),
    ("礦泉水", "飲用水", "純水", "鹼性離子水"),
    ("衛生棉", "日用衛生棉", "夜用衛生棉"),
    ("洗衣精", "洗衣液", "濃縮洗衣精"),
    ("洗衣球", "洗衣膠囊", "凝珠"),
)

# 正規化數字與符號
_FULLWIDTH_TRANS = str.maketrans({
    "×": "x",
    "✕": "x",
    "✖": "x",
    "＊": "*",
    "／": "/",
    "（": "(",
    "）": ")",
    "【": "[",
    "】": "]",
    "　": " ",
})

_MULTIPLIER_SEP = r"(?:\s*(?:x|\*|/|入|組|箱|串|包|袋|瓶|罐|盒|條|桶)\s*)*"

# 物理量：容量（ml / L）
_VOL_PAT = re.compile(
    r"(?P<num>\d+(?:\.\d+)?)\s*(?P<unit>ml|mL|ML|毫升|c\.?c\.?|CC|公升|l|L)(?![a-zA-Z])",
    re.IGNORECASE,
)

# 物理量：重量（g / kg）— 刻意排除 mg 避免誤把「魚油 1000mg 60顆」當成食品克數
_WT_PAT = re.compile(
    r"(?<![a-zA-Z0-9])(?P<num>\d+(?:\.\d+)?)\s*(?P<unit>kg|KG|公斤|公克|克|g|G)(?![a-zA-Z])"
)

# 衛生紙／濕紙巾等主計數單位（抽 / 張）
_SHEET_PAT = re.compile(
    r"(?P<num>\d+)\s*(?P<unit>抽|張)"
)

# 一般計數單位（顆 / 粒 / 錠 / 包 / 入 / 罐 / 瓶 / 盒 / 袋 / 條 / 支 / 杯 / 碗 / 片 / 捲）
_COUNT_PAT = re.compile(
    r"(?P<num>\d+)\s*(?P<unit>顆|粒|錠|膠囊|包|入|罐|瓶|盒|袋|條|支|杯|碗|片|捲|串|箱|組|打)"
)

# 總數提示，例如「共48入」「共 60 包」「共24瓶」
_TOTAL_COUNT_PAT = re.compile(
    r"(?:共|合計|總共)\s*(?P<num>\d+)\s*(?P<unit>抽|張|顆|粒|錠|膠囊|包|入|罐|瓶|盒|袋|條|支|杯|碗|片|捲|串)"
)

_CHAIN_TAIL_UNITS = r"(?:抽|張|顆|粒|錠|包|入|罐|瓶|盒|袋|條|支|杯|碗|片|捲|串|箱|組)"

# 連乘表達式：例如 1000ml x 6入、100抽x12包x4串、250ml*24、150g * 10包
_CHAIN_SPEC_PAT = re.compile(
    r"(?P<base_num>\d+(?:\.\d+)?)\s*"
    r"(?P<base_unit>ml|mL|ML|毫升|c\.?c\.?|CC|公升|l|L|kg|KG|公斤|公克|g|G|抽|張|顆|粒|錠|膠囊|片|捲|包|入|罐|瓶|盒|條|支|杯|碗)"
    rf"(?P<tails>(?:\s*(?:x|\*)\s*\d+\s*{_CHAIN_TAIL_UNITS}?)+)",
    re.IGNORECASE,
)

# 單純乘法前導或後綴（如 "6入 1000ml" 或 "1000ml (24入/箱)" 或 "1000ml/6入"）
_PARENS_MULT_PAT = re.compile(
    r"(?:\(|\[|/)?\s*(?P<num>\d+)\s*(?P<unit>入|包|瓶|罐|盒|袋|串|箱|組|支|片|條|捲|顆|粒|錠)\s*(?:/\s*(?:箱|組|袋|盒|串))?\s*(?:\)|\])?"
)

# 避免誤認非規格數值（例如 100%、3層、24H、2026年、12V、500W）
_IGNORE_CONTEXT_PAT = re.compile(
    r"\d+(?:\.\d+)?\s*(?:%|％|層|H|h|小時|年|月|日|度|W|w|V|v|吋|cm|mm|MB|GB|TB|mg|MG|毫克)"
)


def normalize_text(text: str) -> str:
    """正規化全形字元、繁簡異體字與常見乘號。"""
    s = unicodedata.normalize("NFKC", text or "")
    s = s.translate(_FULLWIDTH_TRANS)
    s = s.replace("臺", "台")
    return s.strip()


def _to_base_volume_ml(num: float, unit: str) -> float:
    u = unit.lower()
    if u in ("l", "公升"):
        return num * 1000.0
    return num  # ml, 毫升, cc


def _to_base_weight_g(num: float, unit: str) -> float:
    u = unit.lower()
    if u in ("kg", "公斤"):
        return num * 1000.0
    return num  # g, 克, 公克


def _extract_chain_multipliers(tails: str) -> list[tuple[int, str]]:
    parts: list[tuple[int, str]] = []
    for m in re.finditer(rf"(?:x|\*)\s*(\d+)\s*({_CHAIN_TAIL_UNITS}?)", tails):
        val = int(m.group(1))
        unit = m.group(2) or "入"
        if 1 <= val <= 1000:
            parts.append((val, unit))
    return parts


def parse_unit_info(
    title: str,
    price: float,
    extra_spec: str = "",
) -> Optional[UnitSpec]:
    """
    解析商品標題中的容量／重量／數量與連乘規格，並換算單位單價。
    - 液體：元 / 100ml
    - 固體：元 / 100g
    - 計數（抽/張/顆/粒/錠/入/包...）：元 / 單位
    """
    if price <= 0:
        return None

    spec = _parse_text_spec(title, price)
    if spec is None and extra_spec:
        spec = _parse_text_spec(extra_spec, price)
    return spec


def _parse_text_spec(raw_text: str, price: float) -> Optional[UnitSpec]:
    text = normalize_text(raw_text)
    if not text:
        return None

    # 移除明確干擾的百分比／功率／年份字串，保留物理規格
    cleaned = _IGNORE_CONTEXT_PAT.sub(" ", text)

    # 先檢查是否有「共N入/包/瓶...」明確總數提示
    total_hint_match = _TOTAL_COUNT_PAT.search(cleaned)
    total_hint_num: Optional[int] = None
    total_hint_unit: Optional[str] = None
    if total_hint_match:
        total_hint_num = int(total_hint_match.group("num"))
        total_hint_unit = total_hint_match.group("unit")

    # 1. 優先偵測「連乘表達式」，例如：
    #    1000ml x 6入、100抽x12包x4串、250mlx2箱_共48入、150g * 10包
    chain_matches = list(_CHAIN_SPEC_PAT.finditer(cleaned))
    best_chain_spec: Optional[UnitSpec] = None

    for cm in chain_matches:
        base_num = float(cm.group("base_num"))
        base_unit_raw = cm.group("base_unit")
        tails = cm.group("tails")
        mults = _extract_chain_multipliers(tails)
        if not mults or base_num <= 0:
            continue

        # 檢查「100抽x12包x4串」vs「250mlx2箱_共48入」
        mult_product = 1
        mult_labels: list[str] = []
        for m_val, m_unit in mults:
            mult_product *= m_val
            mult_labels.append(f"{m_val}{m_unit}")

        # 若標題後面明確標示「共48入」，且乘積不等於48（如 2箱_共48入），以共48入為實際小包裝數量
        effective_mult = mult_product
        effective_desc = " × ".join(mult_labels)
        if total_hint_num and total_hint_num > 0:
            # 確保「共N抽」不是總張數拿來再乘「100抽」
            if total_hint_unit not in ("抽", "張") or base_unit_raw not in ("抽", "張"):
                if total_hint_num != mult_product and total_hint_num >= max(m[0] for m in mults):
                    effective_mult = total_hint_num
                    effective_desc = f"{total_hint_num}{total_hint_unit or '入'}"

        spec = _build_spec_from_base(
            base_num=base_num,
            base_unit_raw=base_unit_raw,
            multiplier=effective_mult,
            mult_desc=effective_desc,
            price=price,
        )
        if spec is not None:
            # 若同時出現多種（例如 先出現 100抽x12包x4串），選總量合理的優先
            if best_chain_spec is None:
                best_chain_spec = spec

    if best_chain_spec is not None:
        return best_chain_spec

    # 2. 衛生紙／紙品抽數優先偵測（如：100抽 12包 4串，沒寫乘號用空格分隔）
    sheet_m = _SHEET_PAT.search(cleaned)
    if sheet_m:
        per_pack = int(sheet_m.group("num"))
        sheet_unit = sheet_m.group("unit")
        if per_pack > 0:
            # 找其他包數/串數/袋數/箱數（排除抽/張本身）
            extra_mult = _find_pack_multiplier(
                cleaned,
                exclude_span=sheet_m.span(),
                total_hint_num=total_hint_num if total_hint_unit not in ("抽", "張") else None,
                total_hint_unit=total_hint_unit,
            )
            total_sheets = per_pack * extra_mult
            unit_price = round(price / total_sheets, 4)
            breakdown = (
                f"{per_pack}{sheet_unit} × {extra_mult}包 = {total_sheets}{sheet_unit}"
                if extra_mult > 1
                else f"{total_sheets}{sheet_unit}"
            )
            return UnitSpec(
                unit_type=UnitType.COUNT,
                total_amount=float(total_sheets),
                base_unit=sheet_unit,
                unit_label=f"元/{sheet_unit}",
                unit_price=unit_price,
                breakdown=breakdown,
            )

    # 3. 單一容量（ml / L）搭配可能存在於別處的入數（如 "義美無糖豆漿 450ml (24入/箱)" 或 "2000ml"）
    vol_matches = [m for m in _VOL_PAT.finditer(cleaned) if float(m.group("num")) > 0]
    if vol_matches:
        # 優先選擇非 0 的合理單瓶容量
        vm = vol_matches[0]
        base_ml = _to_base_volume_ml(float(vm.group("num")), vm.group("unit"))
        # 檢查若有多個容量（如「936ml 2入」vs「1872ml (936ml*2)」），若沒有乘號但有入數
        mult = _find_pack_multiplier(
            cleaned,
            exclude_span=vm.span(),
            total_hint_num=total_hint_num,
            total_hint_unit=total_hint_unit,
        )
        # 若標題同時寫了總容量與單瓶容量（如 1872ml 936ml），避免誤乘
        if len(vol_matches) >= 2:
            v0 = _to_base_volume_ml(float(vol_matches[0].group("num")), vol_matches[0].group("unit"))
            v1 = _to_base_volume_ml(float(vol_matches[1].group("num")), vol_matches[1].group("unit"))
            if mult > 1 and abs(v0 - v1 * mult) < 1e-3:
                base_ml = v0
                mult = 1

        total_ml = base_ml * mult
        if total_ml > 0:
            unit_price = round(price / (total_ml / 100.0), 2)
            base_str = f"{int(base_ml) if base_ml.is_integer() else base_ml}ml"
            total_str = f"{int(total_ml) if total_ml.is_integer() else total_ml}ml"
            breakdown = f"{base_str} × {mult}入 = {total_str}" if mult > 1 else total_str
            return UnitSpec(
                unit_type=UnitType.VOLUME,
                total_amount=total_ml,
                base_unit="ml",
                unit_label="元/100ml",
                unit_price=unit_price,
                breakdown=breakdown,
            )

    # 4. 單一重量（g / kg）搭配可能存在於別處的入數（如 "舒肥雞胸肉 150g 10包"）
    wt_matches = [m for m in _WT_PAT.finditer(cleaned) if float(m.group("num")) > 0]
    if wt_matches:
        wm = wt_matches[0]
        base_g = _to_base_weight_g(float(wm.group("num")), wm.group("unit"))
        mult = _find_pack_multiplier(
            cleaned,
            exclude_span=wm.span(),
            total_hint_num=total_hint_num,
            total_hint_unit=total_hint_unit,
        )
        # 防呆：例如「1.5kg (150g*10包)」時不重複相乘
        if len(wt_matches) >= 2:
            w0 = _to_base_weight_g(float(wt_matches[0].group("num")), wt_matches[0].group("unit"))
            w1 = _to_base_weight_g(float(wt_matches[1].group("num")), wt_matches[1].group("unit"))
            if mult > 1 and abs(w0 - w1 * mult) < 1e-3:
                base_g = w0
                mult = 1

        total_g = base_g * mult
        if total_g > 0:
            unit_price = round(price / (total_g / 100.0), 2)
            base_str = f"{int(base_g) if base_g.is_integer() else base_g}g"
            total_str = f"{int(total_g) if total_g.is_integer() else total_g}g"
            breakdown = f"{base_str} × {mult}入 = {total_str}" if mult > 1 else total_str
            return UnitSpec(
                unit_type=UnitType.WEIGHT,
                total_amount=total_g,
                base_unit="g",
                unit_label="元/100g",
                unit_price=unit_price,
                breakdown=breakdown,
            )

    # 5. 純計數單位（保健食品／日用品：顆、粒、錠、膠囊、包、入、罐、瓶、盒...）
    if total_hint_num and total_hint_num > 0:
        unit = total_hint_unit or "入"
        unit = "顆" if unit == "膠囊" else unit
        unit_price = round(price / total_hint_num, 2)
        return UnitSpec(
            unit_type=UnitType.COUNT,
            total_amount=float(total_hint_num),
            base_unit=unit,
            unit_label=f"元/{unit}",
            unit_price=unit_price,
            breakdown=f"{total_hint_num}{unit}",
        )

    count_matches = [m for m in _COUNT_PAT.finditer(cleaned) if int(m.group("num")) > 0]
    if count_matches:
        # 優先選擇顆/粒/錠/膠囊，其次入/包/罐/瓶/盒
        priority_units = ("顆", "粒", "錠", "膠囊", "片", "捲", "包", "入", "瓶", "罐", "盒", "袋", "條", "支", "杯", "碗")
        chosen = count_matches[0]
        for pu in priority_units:
            hit = next((m for m in count_matches if m.group("unit") == pu), None)
            if hit:
                chosen = hit
                break

        base_cnt = int(chosen.group("num"))
        unit = "顆" if chosen.group("unit") == "膠囊" else chosen.group("unit")
        # 若同標題另有 "x 2瓶" 或 "2盒" 且該數字 != base_cnt
        mult = 1
        for other in count_matches:
            if other.span() == chosen.span():
                continue
            o_unit = other.group("unit")
            o_num = int(other.group("num"))
            if o_unit in ("箱", "串", "組", "盒", "瓶", "罐", "袋") and o_unit != chosen.group("unit") and 1 < o_num <= 24:
                mult *= o_num
                break

        total_cnt = base_cnt * mult
        unit_price = round(price / total_cnt, 2)
        breakdown = f"{base_cnt}{unit} × {mult} = {total_cnt}{unit}" if mult > 1 else f"{total_cnt}{unit}"
        return UnitSpec(
            unit_type=UnitType.COUNT,
            total_amount=float(total_cnt),
            base_unit=unit,
            unit_label=f"元/{unit}",
            unit_price=unit_price,
            breakdown=breakdown,
        )

    return None


def _build_spec_from_base(
    base_num: float,
    base_unit_raw: str,
    multiplier: int,
    mult_desc: str,
    price: float,
) -> Optional[UnitSpec]:
    u_low = base_unit_raw.lower()
    if u_low in ("ml", "毫升", "cc", "c.c.", "c.c", "l", "公升"):
        base_ml = _to_base_volume_ml(base_num, base_unit_raw)
        total_ml = base_ml * multiplier
        if total_ml <= 0:
            return None
        unit_price = round(price / (total_ml / 100.0), 2)
        b_str = f"{int(base_ml) if base_ml.is_integer() else base_ml}ml"
        t_str = f"{int(total_ml) if total_ml.is_integer() else total_ml}ml"
        return UnitSpec(
            unit_type=UnitType.VOLUME,
            total_amount=total_ml,
            base_unit="ml",
            unit_label="元/100ml",
            unit_price=unit_price,
            breakdown=f"{b_str} × {mult_desc} = {t_str}",
        )

    if u_low in ("g", "克", "公克", "kg", "公斤"):
        base_g = _to_base_weight_g(base_num, base_unit_raw)
        total_g = base_g * multiplier
        if total_g <= 0:
            return None
        unit_price = round(price / (total_g / 100.0), 2)
        b_str = f"{int(base_g) if base_g.is_integer() else base_g}g"
        t_str = f"{int(total_g) if total_g.is_integer() else total_g}g"
        return UnitSpec(
            unit_type=UnitType.WEIGHT,
            total_amount=total_g,
            base_unit="g",
            unit_label="元/100g",
            unit_price=unit_price,
            breakdown=f"{b_str} × {mult_desc} = {t_str}",
        )

    # 計數單位
    unit = "顆" if base_unit_raw == "膠囊" else base_unit_raw
    total_cnt = int(base_num) * multiplier
    if total_cnt <= 0:
        return None
    unit_price = round(price / total_cnt, 4 if price / total_cnt < 1 else 2)
    return UnitSpec(
        unit_type=UnitType.COUNT,
        total_amount=float(total_cnt),
        base_unit=unit,
        unit_label=f"元/{unit}",
        unit_price=unit_price,
        breakdown=f"{int(base_num)}{unit} × {mult_desc} = {total_cnt}{unit}",
    )


def _find_pack_multiplier(
    cleaned: str,
    exclude_span: tuple[int, int],
    total_hint_num: Optional[int],
    total_hint_unit: Optional[str],
) -> int:
    if total_hint_num and total_hint_num > 1:
        return total_hint_num

    # 先找乘號後面的純數字，例如 "450ml x 24" 或 "1000ml*6"
    after_text = cleaned[exclude_span[1]:]
    direct_mult = re.match(r"^\s*(?:x|\*|/)\s*(\d+)\b", after_text)
    if direct_mult:
        val = int(direct_mult.group(1))
        if 1 < val <= 500:
            return val

    # 搜尋標題中的包數/入數（排除 exclude_span 本身，並忽略「1組」「1箱」「1入」等無效倍數）
    mult = 1
    seen_units: set[str] = set()
    for pm in _PARENS_MULT_PAT.finditer(cleaned):
        if pm.start() < exclude_span[1] and pm.end() > exclude_span[0]:
            continue
        val = int(pm.group("num"))
        unit = pm.group("unit")
        # 避免 "1入" 或把 "100%..." 抓進來
        if 1 < val <= 200 and unit not in seen_units:
            # 防止重複乘入如「6入 6瓶」
            if unit in ("入", "包", "瓶", "罐", "盒", "袋", "條", "支", "片", "捲"):
                # 若已經抓過主要小包裝單位，只允許外箱/串乘上去
                if seen_units and unit not in ("串", "箱", "組"):
                    continue
            mult *= val
            seen_units.add(unit)
            if len(seen_units) >= 2:
                break
    return mult


def _expand_token_variants(token: str) -> list[str]:
    """針對單一關鍵字產生同義詞候選列表（例如「無糖豆漿」-> 包含無加糖豆奶組合）。"""
    variants = {token}
    # 嘗試對複合中文詞進行替換
    for group in SYNONYM_GROUPS:
        for member in group:
            if member in token:
                for alt in group:
                    variants.add(token.replace(member, alt))
    return list(variants)


def compute_relevance(title: str, keyword: str) -> tuple[bool, float]:
    """
    關鍵字相關性與干擾商品過濾：
    1. 自動剔除「二手 / 空盒 / 代購費 / 加價購 / 配件 / 試用包」等干擾詞。
    2. 檢查核心關鍵字（含台灣採買常見同義字如 無糖<->無加糖、豆漿<->豆奶）是否存在。
    回傳: (is_relevant, score 0.0~1.0)
    """
    norm_title = normalize_text(title).lower()
    norm_kw = normalize_text(keyword).lower()
    if not norm_title or not norm_kw:
        return False, 0.0

    # 1. 干擾詞過濾（僅當使用者沒主動搜尋該詞時剔除）
    for noise in NOISE_KEYWORDS:
        if noise in norm_title and noise not in norm_kw:
            return False, 0.0

    # 器具後綴過濾（例如搜尋「豆漿」卻抓到「豆漿機」）
    kw_compact = norm_kw.replace(" ", "")
    for suffix in APPLIANCE_SUFFIXES:
        if suffix not in kw_compact:
            if f"{kw_compact}{suffix}" in norm_title:
                return False, 0.0
            # 若為複合詞最後一字接器具詞（如 "豆漿" + "機"）
            for part in norm_kw.split():
                if len(part) >= 2 and f"{part}{suffix}" in norm_title:
                    return False, 0.0

    # 特殊品類排除：搜「衛生紙」不希望混入「濕紙巾」（除非使用者搜濕紙巾）
    if "衛生紙" in kw_compact and "濕" not in kw_compact:
        if "濕紙巾" in norm_title or "濕巾" in norm_title:
            return False, 0.0

    # 2. 切分關鍵字（支援空白分隔或連續中文詞組拆解）
    raw_tokens = [t for t in re.split(r"\s+", norm_kw) if t]
    if not raw_tokens:
        return False, 0.0

    matched_tokens = 0
    exact_hits = 0

    for tok in raw_tokens:
        if tok in norm_title:
            matched_tokens += 1
            exact_hits += 1
            continue

        # 檢查同義詞變體（支援「無糖豆漿」->「無加糖豆奶」等）
        variants = _expand_token_variants(tok)
        if any(v in norm_title for v in variants):
            matched_tokens += 1
            continue

        # 若為較長連續中文字詞（如「無糖豆漿」或「義美無糖豆漿」），拆解子詞比對
        if len(tok) >= 4 and re.fullmatch(r"[\u4e00-\u9fff]+", tok):
            # 切分為二字片段或依已知同義前綴拆分
            sub_hits = 0
            sub_chunks: list[str] = []
            rem = tok
            for group in SYNONYM_GROUPS:
                for member in sorted(group, key=len, reverse=True):
                    if member in rem:
                        sub_chunks.append(member)
                        rem = rem.replace(member, " ", 1)
            for leftover in rem.split():
                if leftover:
                    sub_chunks.append(leftover)

            if len(sub_chunks) >= 2:
                for chunk in sub_chunks:
                    c_vars = _expand_token_variants(chunk)
                    if any(cv in norm_title for cv in c_vars):
                        sub_hits += 1
                if sub_hits == len(sub_chunks):
                    matched_tokens += 1
                    continue

            # 最後退回雙字 bigram 覆蓋率（需 >= 60% 且核心名詞命中）
            bigrams = [tok[i:i+2] for i in range(len(tok) - 1)]
            bg_hits = sum(1 for bg in bigrams if bg in norm_title)
            if bigrams and (bg_hits / len(bigrams)) >= 0.6:
                matched_tokens += 1
                continue

    if matched_tokens < len(raw_tokens):
        return False, 0.0

    # 計算相關性分數（完全字面命中權重較高）
    score = 0.75 + 0.25 * (exact_hits / len(raw_tokens))
    # 若為黃豆/豆粉等關鍵字堆砌標題（僅在括號末尾塞入關鍵字），稍微降權
    if re.search(r"\([^)]*" + re.escape(kw_compact) + r"[^)]*\)$", norm_title):
        score -= 0.15

    return True, round(max(0.1, min(1.0, score)), 3)
