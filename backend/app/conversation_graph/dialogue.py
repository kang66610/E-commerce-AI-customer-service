"""Resolve read-only references against the last displayed results in this conversation."""
import re


def ordinal(text, units, size):
    match = re.search(rf"(?:第([一二三四五六七八九\d]+)|([前后]一?|最后一|首))({units})", text)
    if not match:
        return None
    number, position, _ = match.groups()
    if position:
        return size - 1 if "后" in position else 0
    return int(number[:6]) - 1 if number.isdecimal() else "一二三四五六七八九".find(number)


def product_reference(text, context):
    filters = context.get("product_filters") or {}
    choices = filters.get("choices", [])
    focused = "product" in context.get("focus", [])
    units = "款|件|台|副" + ("|个" if focused and "order" not in context["focus"] else "")
    index = ordinal(text, units, len(choices))
    if index is not None:
        return choices[index] if 0 <= index < len(choices) else ""
    if re.search(r"这款|那款|该商品|刚才的商品", text) or (
            focused and re.fullmatch(r"(?:那|它|这个|那个|这款|它的)*(?:还有货|有货|库存|多少钱|价格|售价|什么价|还有库存)(?:多少|呢|吗|怎么样|是多少)?", text)):
        return filters.get("selected") or (choices[0] if len(choices) == 1 else "")
    return None


def order_reference(text, context):
    choices = context.get("order_choices", [])
    focused = "order" in context.get("focus", [])
    index = ordinal(text, "单|笔" + ("|个" if focused and "product" not in context["focus"] else ""), len(choices))
    if index is not None:
        return (choices[index] or "") if 0 <= index < len(choices) else ""
    if focused and re.fullmatch(r"(?:那)?另(?:外)?一单(?:呢)?", text):
        current = context.get("active_order_no")
        if current in choices and len(choices) == 2:
            return choices[1 - choices.index(current)] or ""
        return ""
    if focused and re.search(r"^(?:那(?:么)?|它|这个|还|现在|已经|请问|这笔|订单|运单)*(?:能退|可以退|能不能退|能否退|符合退货|实付|实际|付了|花了|优惠了|到哪|发货了|签收了|送到了|物流|快递|什么时候发货)", text):
        return context.get("active_order_no") or ""
    return None


def policy_followup(text, context):
    """Only carry a published topic/title across elliptical questions, never an answer."""
    prior = context.get("policy_focus")
    if not prior or "faq" not in context.get("focus", []):
        return None
    topic, title = prior["topic"], prior["title"]
    if re.fullmatch(r"(?:那(?:么)?|如果是|要是|是|这种|这个|它)*(?:个人原因|质量问题|商品质量问题|不喜欢|选错款式|商家原因|自己原因|谁出|谁付|谁承担)(?:的话)?(?:呢|怎么办|怎么算)?", text):
        if re.search("运费|邮费", title):
            return topic, title
    if topic == "return" and re.fullmatch(r"(?:那么?)?(?:寄回|退回)?(?:运费|邮费|快递费)(?:呢|怎么算|谁出|谁付|由谁承担|谁承担)?", text):
        return topic, "退货运费由谁承担？"
    if re.fullmatch(r"(?:那(?:么)?|它|这个|该)?(?:需要什么材料|要准备什么|怎么申请|几天内|期限多久|怎么用|怎么参加|有什么条件|门槛多少|怎么操作)(?:呢|啊)?", text):
        return topic, f"{title} {text}"
    return None
