"""Minimize text shared with models and retrieval analytics."""
import re

ORDER_NUMBER = re.compile(r"(?i)(?<![a-z0-9])(?:ORD|TK|TRK|SF|YT|JD|ZTO|YTO)[-_]?[A-Z0-9]{3,}")
CONTACT = re.compile(r"[\w.+-]+@[\w.-]+\.\w+|(?<!\d)(?:\+?\d[\s-]*){7,19}[Xx]?")
NAME = re.compile(r"(?:姓名|收件人|联系人|我叫|收货人)[为是：:\s]*[\u4e00-\u9fffA-Za-z· ]{2,24}")
ADDRESS = re.compile(r"(?:地址[为是：:\s]*|[\u4e00-\u9fff]{2,10}(?:省|市|自治区|街道|小区|大道|路|巷|街))[^，,。；;\n]*")


def redact(text):
    text = ORDER_NUMBER.sub("[订单号]", text)
    text = CONTACT.sub("[联系方式]", text)
    text = NAME.sub("[姓名]", text)
    return ADDRESS.sub("[地址]", text)
