from mall_service.models.category import Category, CategoryAttribute, CategoryAttributes

_CATEGORIES = [
    Category(id="phone", name="手机", aliases=["智能手机", "移动电话", "iPhone", "安卓手机"]),
    Category(
        id="laptop",
        name="笔记本电脑",
        aliases=["电脑", "笔记本", "手提电脑", "MacBook", "轻薄本", "游戏本"],
    ),
]

_COLOR = CategoryAttribute(key="color", label="颜色", type="text", aliases=["配色", "机身颜色"])
_STORAGE = CategoryAttribute(
    key="memory_size",
    label="存储容量",
    type="number",
    unit="GB",
    aliases=["存储", "ROM", "机身容量", "硬盘容量", "固态硬盘", "SSD"],
)
_RAM = CategoryAttribute(
    key="ram_size",
    label="运行内存",
    type="number",
    unit="GB",
    aliases=["内存", "RAM", "运存"],
)
_SCREEN = CategoryAttribute(
    key="screen_size",
    label="屏幕尺寸",
    type="number",
    unit="英寸",
    aliases=["屏幕大小", "寸"],
)
_ATTRIBUTES = {
    "phone": [
        _COLOR,
        _STORAGE,
        _RAM,
        _SCREEN,
        CategoryAttribute(key="network", label="网络制式", type="text", aliases=["4G", "5G"]),
        CategoryAttribute(key="esim", label="eSIM", type="boolean", aliases=["电子 SIM"]),
    ],
    "laptop": [
        _COLOR,
        CategoryAttribute(
            key="appearance_style", label="外观风格", type="text", aliases=["外观", "风格", "机身风格"]
        ),
        _STORAGE,
        _RAM,
        _SCREEN,
        CategoryAttribute(
            key="weight", label="机身重量", type="number", unit="kg", aliases=["重量"]
        ),
        CategoryAttribute(key="processor", label="处理器", type="text", aliases=["CPU"]),
        CategoryAttribute(key="graphics", label="显卡", type="text", aliases=["GPU"]),
        CategoryAttribute(
            key="battery_life", label="标称续航", type="number", unit="小时",
            aliases=["续航", "电池续航", "电池使用时间"],
        ),
        CategoryAttribute(
            key="usb_c_ports", label="USB-C 接口数量", type="number", unit="个",
            aliases=["USB-C 接口", "Type-C 接口", "USB C 接口"],
        ),
    ],
}


def list_all() -> list[Category]:
    return _CATEGORIES


def get_attributes(category_id: str) -> CategoryAttributes | None:
    attributes = _ATTRIBUTES.get(category_id)
    if attributes is None:
        return None
    return CategoryAttributes(category_id=category_id, attributes=attributes)
