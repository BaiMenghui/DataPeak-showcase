"""DataPeak 模拟业务数据生成脚本（阶段 1 扩充版）。

生成 8 张表的 synthetic/demo 数据，输出到 data/seed_data.sql：
- 客户 500、商品 60（6 类）、渠道 3、订单约 2000、支付约 1800、退款约 120。
- 时间跨度 12 个月（相对 NOW() 偏移，保证"最近 30 天"始终有数据）。
- 固定随机种子（SEED=42），数据内容可复现。
- 主动植入趋势/异常：
  1. 大促峰值：6 月、11 月订单量翻倍；
  2. 地区下滑：东北地区后半年销量明显下降；
  3. 退款异常：某数码商品退款率约 20%（正常约 5%）。

用法：
    cd backend
    .venv/Scripts/python.exe ../scripts/seed/generate_data.py
输出：data/seed_data.sql（相对项目根）。
"""
from __future__ import annotations

import random
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP

SEED = 42
BASE = datetime.now()  # 基准日期（相对当前，保证演示时"最近 N 天"有数据）

REGIONS = ["华东", "华北", "华南", "西南", "东北"]
CHANNELS = ["线上商城", "线下门店", "直播带货"]

SURNAMES = ["张", "李", "王", "刘", "陈", "杨", "赵", "黄", "周", "吴",
            "徐", "孙", "马", "朱", "胡", "郭", "何", "林", "罗", "郑",
            "梁", "谢", "宋", "唐", "许", "韩", "冯", "邓", "曹", "彭"]
GIVEN = ["伟", "娜", "强", "洋", "静", "帆", "敏", "磊", "杰", "婷",
         "爽", "坤", "丽", "雪", "阳", "晴", "军", "丹", "翔", "峰",
         "琳", "涛", "芳", "刚", "梅", "斌", "娟", "龙", "霞", "鹏"]

# 商品：6 类 × 10 个（名称 + 价格范围）
CATEGORIES = ["数码电子", "家居生活", "服饰鞋包", "食品饮料", "运动户外", "图书文娱"]
PRODUCTS = {
    "数码电子": [("智能手机", 4999), ("无线蓝牙耳机", 399), ("智能手表", 1299), ("笔记本电脑", 5999),
               ("平板电脑", 2999), ("便携充电宝", 129), ("蓝牙音箱", 299), ("智能手环", 249),
               ("数码相机", 3499), ("机械键盘", 499)],
    "家居生活": [("北欧实木餐桌", 1899), ("记忆棉枕头", 199), ("加湿器", 259), ("香薰蜡烛礼盒", 89),
               ("落地灯", 399), ("收纳箱", 59), ("遮光窗帘", 299), ("羊毛地毯", 599),
               ("四件套", 459), ("陶瓷餐具", 269)],
    "服饰鞋包": [("纯棉基础T恤", 79), ("轻便跑步鞋", 459), ("简约双肩包", 299), ("羊毛围巾", 159),
               ("牛仔裤", 259), ("轻薄羽绒服", 699), ("碎花连衣裙", 329), ("休闲皮鞋", 399),
               ("棒球帽", 89), ("运动袜", 39)],
    "食品饮料": [("精品咖啡豆", 128), ("坚果礼盒", 168), ("有机牛奶", 59), ("精酿啤酒套装", 199),
               ("明前龙井茶", 399), ("野生蜂蜜", 89), ("燕麦片", 49), ("黑巧克力", 69),
               ("橄榄油", 159), ("天然矿泉水", 39)],
    "运动户外": [("瑜伽垫", 119), ("户外帐篷", 699), ("运动水壶", 69), ("登山杖", 189),
               ("可调哑铃", 399), ("竞速跳绳", 49), ("泳镜", 99), ("露营灯", 129),
               ("冲锋衣", 899), ("睡袋", 259)],
    "图书文娱": [("畅销小说", 49), ("编程实战指南", 99), ("儿童绘本套装", 159), ("桌游卡牌", 129),
               ("科幻小说全集", 199), ("历史传记", 89), ("漫画集", 59), ("硬笔字帖", 29),
               ("拼图", 79), ("绘画套装", 119)],
}
BRANDS = ["星云", "极光", "自然家", "悦动", "臻品", "文轩", "自营"]

# 高退款异常商品：product_id=1（智能手机），其订单退款率约 20%（正常约 3%）
HIGH_REFUND_PRODUCT = 1


def _d(n) -> Decimal:
    """转 Decimal，保留 2 位小数（金额统一用 Decimal，避免浮点误差）。"""
    return Decimal(str(round(float(n), 2))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _days_ago(days: float) -> str:
    """相对 NOW() 的天数偏移 SQL 表达式。"""
    return f"NOW() - INTERVAL '{int(round(days))} days'"


class Generator:
    def __init__(self) -> None:
        self.rng = random.Random(SEED)
        self.lines: list[str] = []

    # ---- 工具 ----
    def _push(self, sql: str) -> None:
        self.lines.append(sql)

    def _gen_names(self, n: int) -> list[str]:
        names: list[str] = []
        seen: set[str] = set()
        while len(names) < n:
            name = self.rng.choice(SURNAMES) + self.rng.choice(GIVEN)
            if name not in seen:
                seen.add(name)
                names.append(name)
        return names

    # ---- 各表生成 ----
    def gen_categories(self) -> None:
        self._push("-- 商品类别")
        self._push("TRUNCATE refunds, payments, order_items, orders, products, channels, users, categories RESTART IDENTITY CASCADE;")
        for i, name in enumerate(CATEGORIES, start=1):
            self._push(f"INSERT INTO categories (id, name) VALUES ({i}, '{name}');")

    def gen_channels(self) -> None:
        self._push("\n-- 销售渠道")
        for i, name in enumerate(CHANNELS, start=1):
            self._push(f"INSERT INTO channels (id, name) VALUES ({i}, '{name}');")

    def gen_users(self, n: int = 500) -> None:
        self._push("\n-- 客户（500 人，5 地区）")
        names = self._gen_names(n)
        rows = []
        for i, name in enumerate(names, start=1):
            region = REGIONS[(i - 1) % 5]  # 确定性映射（user_id % 5 对应固定地区），与 _sample_user 一致
            reg_days = self.rng.uniform(365, 730)  # 注册早于订单
            rows.append(f"({i}, '{name}', '{region}', {_days_ago(reg_days)})")
        for chunk in _chunks(rows, 50):
            self._push("INSERT INTO users (id, name, region, created_at) VALUES "
                       + ", ".join(chunk) + ";")

    def gen_products(self) -> None:
        self._push("\n-- 商品（60 个，6 类 × 10）")
        rows = []
        pid = 1
        for cat_idx, cat in enumerate(CATEGORIES, start=1):
            for name, price in PRODUCTS[cat]:
                cost = _d(price * self.rng.uniform(0.5, 0.7))
                brand = self.rng.choice(BRANDS)
                created_days = self.rng.uniform(400, 800)
                rows.append(f"({pid}, '{name}', {cat_idx}, {price}, '{brand}', {cost}, {_days_ago(created_days)})")
                pid += 1
        for chunk in _chunks(rows, 30):
            self._push("INSERT INTO products (id, name, category_id, price, brand, cost_price, created_at) VALUES "
                       + ", ".join(chunk) + ";")

    # ---- 订单核心 ----
    def _sample_days(self) -> float:
        """加权采样天数：6 月/11 月大促翻倍，近期（<30 天）适当保证。"""
        while True:
            days = self.rng.uniform(0, 365)
            month = (BASE - timedelta(days=days)).month
            w = 2.0 if month in (6, 11) else 1.0
            if days < 30:
                w *= 1.3
            if self.rng.random() < w / 2.0:
                return days

    def _sample_user(self, days: float) -> int:
        """加权采样客户：东北地区最近半年销量下滑（days 越小越近期）。"""
        while True:
            user_id = self.rng.randint(1, 500)
            region = REGIONS[(user_id - 1) % 5]
            w = 0.15 if (region == "东北" and days < 180) else 1.0
            if self.rng.random() < w:
                return user_id

    def gen_orders(self, target: int = 2000) -> None:
        self._push("\n-- 订单 + 明细（约 2000 单，12 个月跨度）")
        oid = 1
        iid = 1
        orders_rows = []
        items_rows = []
        order_meta = []  # (order_id, status, paid_amount, days, product_ids)

        for _ in range(target):
            days = self._sample_days()
            user_id = self._sample_user(days)
            status = self.rng.choices(
                ["completed", "pending", "cancelled", "refunded"],
                weights=[80, 8, 7, 5],
            )[0]
            channel_id = self.rng.randint(1, 3)
            orders_rows.append(f"({oid}, {user_id}, {_days_ago(days)}, '{status}', {channel_id})")

            # 明细：1-3 件，金额用商品价快照 + 折扣
            n_items = self.rng.randint(1, 3)
            order_paid = _d(0)
            product_ids = []
            for _ in range(n_items):
                product_id = self.rng.randint(1, 60)
                product_ids.append(product_id)
                # 商品价（从 PRODUCTS 查，这里用映射表简化）
                price = _product_price(product_id)
                qty = self.rng.randint(1, 3)
                discount = _d(float(price) * self.rng.uniform(0, 0.1))  # 折扣 0-10%
                items_rows.append(f"({iid}, {oid}, {product_id}, {qty}, {price}, {discount})")
                order_paid += _d((price * qty) - discount)
                iid += 1
            order_meta.append((oid, status, order_paid, days, product_ids))
            oid += 1

        for chunk in _chunks(orders_rows, 100):
            self._push("INSERT INTO orders (id, user_id, order_time, status, channel_id) VALUES "
                       + ", ".join(chunk) + ";")
        for chunk in _chunks(items_rows, 100):
            self._push("INSERT INTO order_items (id, order_id, product_id, quantity, unit_price, discount_amount) VALUES "
                       + ", ".join(chunk) + ";")

        self.order_meta = order_meta

    def gen_payments(self) -> None:
        self._push("\n-- 支付（completed/refunded 订单大部分支付成功）")
        rows = []
        pid = 1
        for oid, status, paid, _days, _pids in self.order_meta:
            if status not in ("completed", "refunded"):
                continue
            if self.rng.random() < 0.95:  # 95% 有支付
                pay_status = self.rng.choices(["success", "failed", "pending"], weights=[95, 3, 2])[0]
                paid_at = _days_ago(_days - self.rng.uniform(0, 0.5))
                rows.append(f"({pid}, {oid}, {paid_at}, {paid}, '{pay_status}')")
                pid += 1
        for chunk in _chunks(rows, 100):
            self._push("INSERT INTO payments (id, order_id, paid_at, paid_amount, status) VALUES "
                       + ", ".join(chunk) + ";")

    def gen_refunds(self) -> None:
        self._push("\n-- 退款（refunded 订单 + 少量 completed 订单，某商品退款率异常）")
        rows = []
        rid = 1
        for oid, status, paid, _days, product_ids in self.order_meta:
            if status == "refunded":
                # 整单退款（退一个明细）
                rows.append(f"({rid}, {oid}, NULL, {_days_ago(_days - self.rng.uniform(1, 7))}, {paid}, 'success')")
                rid += 1
            elif status == "completed":
                # 部分退款：含高退款商品（智能手机）的订单退款率约 20%，正常约 3%
                refund_prob = 0.20 if HIGH_REFUND_PRODUCT in product_ids else 0.03
                if self.rng.random() < refund_prob:
                    refund_amt = _d(float(paid) * self.rng.uniform(0.2, 0.6))
                    rows.append(f"({rid}, {oid}, NULL, {_days_ago(_days - self.rng.uniform(1, 10))}, {refund_amt}, 'success')")
                    rid += 1
        for chunk in _chunks(rows, 100):
            self._push("INSERT INTO refunds (id, order_id, order_item_id, refund_time, refund_amount, status) VALUES "
                       + ", ".join(chunk) + ";")

    def run(self) -> None:
        self.gen_categories()
        self.gen_channels()
        self.gen_users()
        self.gen_products()
        self.gen_orders()
        self.gen_payments()
        self.gen_refunds()
        return self.lines


def _chunks(lst, n):
    for i in range(0, len(lst), n):
        yield lst[i:i + n]


def _product_price(pid: int) -> Decimal:
    """根据商品 id 返回价（与 gen_products 的生成逻辑一致，用确定性映射）。"""
    # 用固定映射：每个商品的价格由 PRODUCTS 列表顺序决定
    flat = [(name, price) for cat in CATEGORIES for name, price in PRODUCTS[cat]]
    return _d(flat[(pid - 1) % 60][1])


def main() -> None:
    g = Generator()
    lines = g.run()
    out = (
        "-- ============================================================\n"
        "-- DataPeak 模拟业务数据（synthetic/demo data，固定种子 SEED=42）\n"
        "-- 生成脚本：scripts/seed/generate_data.py\n"
        "-- 时间相对 NOW() 偏移 12 个月；金额 NUMERIC 精确。\n"
        "-- 注意：本数据为合成演示数据，不冒充真实客户数据。\n"
        "-- ============================================================\n\n"
        + "\n".join(lines)
        + "\n"
    )
    import os
    out_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "init_db", "seed_data.sql")
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(out)
    print(f"✅ 生成完成：{out_path}")
    print(f"   客户 500 / 商品 60 / 渠道 3 / 订单约 2000 / 支付与退款若干")
    print("   趋势：6月·11月大促翻倍；东北后半年下滑；某商品退款率异常")


if __name__ == "__main__":
    main()
