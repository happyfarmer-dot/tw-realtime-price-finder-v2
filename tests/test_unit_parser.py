from __future__ import annotations

import pytest

from app.engine.unit_parser import compute_relevance, parse_unit_info
from app.models import UnitType


def test_volume_chain_spec():
    spec = parse_unit_info("【義美】無加糖濃豆奶 1000ml x 6入", 390)
    assert spec is not None
    assert spec.unit_type == UnitType.VOLUME
    assert spec.total_amount == 6000.0
    assert spec.unit_label == "元/100ml"
    assert spec.unit_price == 6.5


def test_volume_total_hint_overrides_box_multiplier():
    spec = parse_unit_info("【農會牌】黑豆奶 250mlx2箱_共48入", 680)
    assert spec is not None
    assert spec.unit_type == UnitType.VOLUME
    assert spec.total_amount == 12000.0
    assert spec.unit_price == round(680 / 120.0, 2)


def test_tissue_triple_chain_multiplication():
    spec = parse_unit_info("舒潔三層抽取衛生紙 100抽x12包x4串", 649)
    assert spec is not None
    assert spec.unit_type == UnitType.COUNT
    assert spec.base_unit == "抽"
    assert spec.total_amount == 4800.0
    assert spec.unit_label == "元/抽"
    assert spec.unit_price == round(649 / 4800.0, 4)


def test_weight_normalization_kg_and_g():
    spec = parse_unit_info("台糖 砂糖 1.5kg x 2包", 150)
    assert spec is not None
    assert spec.unit_type == UnitType.WEIGHT
    assert spec.total_amount == 3000.0
    assert spec.unit_label == "元/100g"
    assert spec.unit_price == 5.0


def test_weight_avoid_double_counting_parens():
    spec = parse_unit_info("卜蜂 經典嫩雞胸肉 1.5kg (150g*10片)", 450)
    assert spec is not None
    assert spec.unit_type == UnitType.WEIGHT
    assert spec.total_amount == 1500.0
    assert spec.unit_price == 30.0


def test_supplement_count_ignores_mg():
    spec = parse_unit_info("白蘭氏 深海魚油 1000mg 60顆 x 2瓶", 1200)
    assert spec is not None
    assert spec.unit_type == UnitType.COUNT
    assert spec.base_unit == "顆"
    assert spec.total_amount == 120.0
    assert spec.unit_price == 10.0


def test_unparseable_returns_none():
    assert parse_unit_info("超值精選好禮組 限量優惠", 299) is None


def test_noise_filter_and_synonym_relevance():
    assert compute_relevance("義美無加糖豆奶2000ml", "無糖豆漿")[0] is True
    assert compute_relevance("【二手】豆漿機 空盒 加價購", "無糖豆漿")[0] is False
    assert compute_relevance("九陽全自動豆漿機", "無糖豆漿")[0] is False
    assert compute_relevance("純棉濕紙巾 80抽", "衛生紙")[0] is False
    assert compute_relevance("舒潔三層抽取衛生紙 100抽x12包", "衛生紙")[0] is True
