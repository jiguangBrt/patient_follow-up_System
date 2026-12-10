import json
from functools import lru_cache
from pathlib import Path

ETHNICITIES = (
    "汉族", "蒙古族", "回族", "藏族", "维吾尔族", "苗族", "彝族", "壮族",
    "布依族", "朝鲜族", "满族", "侗族", "瑶族", "白族", "土家族", "哈尼族",
    "哈萨克族", "傣族", "黎族", "傈僳族", "佤族", "畲族", "高山族", "拉祜族",
    "水族", "东乡族", "纳西族", "景颇族", "柯尔克孜族", "土族", "达斡尔族", "仫佬族",
    "羌族", "布朗族", "撒拉族", "毛南族", "仡佬族", "锡伯族", "阿昌族", "普米族",
    "塔吉克族", "怒族", "乌孜别克族", "俄罗斯族", "鄂温克族", "德昂族", "保安族", "裕固族",
    "京族", "塔塔尔族", "独龙族", "鄂伦春族", "赫哲族", "门巴族", "珞巴族", "基诺族",
)
DIET_OPTIONS = (
    "辛辣", "高盐", "腌制", "烧烤烟熏", "清淡", "新鲜蔬菜水果",
    "素食", "夜宵", "不吃早餐", "咖啡", "茶", "其他",
)
DRINKING_FREQUENCIES = ("几乎每天", "每周3-5次", "每周1-2次", "每月1-2次", "更少")


@lru_cache
def region_data():
    path = Path(__file__).resolve().parent / "web" / "regions.json"
    return json.loads(path.read_text(encoding="utf-8"))


def region_label(basic):
    province_code = basic.get("province_code")
    if not province_code:
        return "未说明"
    for province in region_data()["provinces"]:
        if province["code"] != province_code:
            continue
        names = [province["name"]]
        city = next((item for item in province["cities"] if item["code"] == basic.get("city_code")), None)
        if city:
            if city["name"] != province["name"]:
                names.append(city["name"])
            district = next((item for item in city["districts"] if item["code"] == basic.get("district_code")), None)
            if district:
                names.append(district["name"])
        return " ".join(names)
    return "未说明"


def valid_region(basic):
    province_code = basic.get("province_code")
    city_code = basic.get("city_code")
    district_code = basic.get("district_code")
    if not any((province_code, city_code, district_code)):
        return True
    province = next((item for item in region_data()["provinces"] if item["code"] == province_code), None)
    if not province:
        return False
    if not province["cities"]:
        return city_code is None and district_code is None
    if city_code is None:
        return district_code is None
    city = next((item for item in province["cities"] if item["code"] == city_code), None)
    if not city:
        return False
    return district_code is None or any(item["code"] == district_code for item in city["districts"])
