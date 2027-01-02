def get_category_emoji(category: str) -> str:
    mapping = {
        "אוכל בחוץ וקפה": "☕",
        "סופר וקניות לבית": "🛒",
        "תחבורה": "🚗",
        "דיור וחשבונות": "🏠",
        "בריאות ופארם": "💊",
        "בילויים ופנאי": "🎉",
        "הכנסות": "💰",
        "אחר": "📦",
    }
    return mapping.get(category, "📌")


def format_short_amount(amount: float) -> str:
    if float(amount).is_integer():
        return str(int(amount))
    return f"{amount:.2f}"


def format_summary_for_whatsapp_short(summary: dict) -> str:
    month = summary.get("month")
    year = summary.get("year")
    expenses_total = summary.get("expenses_total", 0)
    categories = summary.get("categories", [])

    lines = [f"📊 סיכום {month}/{year}", ""]

    if expenses_total <= 0 or not categories:
        lines.append("אין הוצאות בחודש הזה.")
        return "\n".join(lines)

    for item in categories:
        category = item["category"]
        amount = item["amount"]
        percent = 0 if expenses_total == 0 else (amount / expenses_total) * 100
        emoji = get_category_emoji(category)

        lines.append(
            f"{emoji} {category}: {format_short_amount(amount)} ₪ ({percent:.0f}%)"
        )

    lines.append("")
    lines.append(f"סה״כ: {format_short_amount(expenses_total)} ₪")

    return "\n".join(lines)


def format_transactions_for_whatsapp_short(
    transactions,
    include_delete_hint: bool = False,
    title: str = None,
) -> str:
    if not transactions:
        return "📭 אין רשומות עדיין." if title else "📭 אין רשומות לחודש הזה."

    lines = [title or "📋 רשומות החודש", ""]

    for index, tx in enumerate(transactions, start=1):
        emoji = get_category_emoji(tx.category)
        amount = format_short_amount(tx.amount)
        description = tx.description if tx.description else "ללא תיאור"
        lines.append(f"{index}. {emoji} {description} — {amount} ₪")

    if include_delete_hint:
        lines.append("")
        lines.append("🗑️ שלח מספר אחד או כמה מספרים למחיקה")

    return "\n".join(lines)


def format_updated_transaction_message(transaction) -> str:
    emoji = get_category_emoji(transaction.category)
    amount = format_short_amount(transaction.amount)
    return f"✏️ עודכן: {amount} ₪ · {emoji} {transaction.category}"


def format_added_transaction_message(parsed: dict) -> str:
    emoji = get_category_emoji(parsed["category"])
    amount = format_short_amount(parsed["amount"])

    if parsed["type"] == "income":
        return f"💰 נוספה הכנסה של {amount} ₪ לקטגוריה: {emoji} {parsed['category']}"

    return f"✅ נוסף {amount} ₪ לקטגוריה: {emoji} {parsed['category']}"


def format_recurring_for_whatsapp(recurring_list) -> str:
    if not recurring_list:
        return "📭 אין הוראות קבע פעילות."

    lines = ["🔁 הוראות קבע", ""]

    for index, r in enumerate(recurring_list, start=1):
        emoji = get_category_emoji(r.category)
        amount = format_short_amount(r.amount)
        lines.append(f"{index}. {emoji} {r.description} — {amount} ₪ (כל {r.day_of_month} לחודש)")

    return "\n".join(lines)


def format_added_recurring_message(recurring, materialized_now: bool) -> str:
    emoji = get_category_emoji(recurring.category)
    amount = format_short_amount(recurring.amount)
    lines = [
        f"✅ נוספה הוראת קבע: {emoji} {recurring.description} — {amount} ₪ בכל {recurring.day_of_month} לחודש"
    ]

    if materialized_now:
        lines.append("נוספה רשומה גם לחודש הנוכחי.")

    return "\n".join(lines)


def format_deleted_recurring_message(deleted_items: list[str]) -> str:
    if not deleted_items:
        return "לא נמצאו הוראות קבע למחיקה."

    deleted_text = "\n".join(deleted_items)
    return f"🗑️ בוטלו {len(deleted_items)} הוראות קבע:\n\n{deleted_text}"


def format_deleted_transactions_message(deleted_items: list[str]) -> str:
    if not deleted_items:
        return "לא נמצאו רשומות למחיקה."

    deleted_text = "\n".join(deleted_items)
    return f"🗑️ נמחקו {len(deleted_items)} רשומות:\n\n{deleted_text}"


def format_help_message():
    return """💡 איך משתמשים בבוט?

📝 הוספת רשומה
שלח שם חנות וסכום.
לדוגמה:
ארומה 15
שופרסל 200
משכורת 12000

כמה רשומות בהודעה אחת:
ארומה 20 סופר 30
או שורה לכל רשומה.

📋 הצג / רשומות
מציג את כל הרשומות של החודש הנוכחי.

📊 סיכום
מציג סיכום הוצאות לפי חודש שתבחר.

🌐 אתר
שולח קישור מאובטח לאתר.

✏️ עדכן
מאפשר לבחור רשומה קיימת ולעדכן אותה.

🗑️ מחק
מאפשר לבחור רשומה קיימת ולמחוק אותה.

🔁 הוראת קבע
מאפשר להגדיר תשלום חודשי קבוע (כמו שכירות או ביטוח) שייווסף אוטומטית כל חודש, בלי צורך להזין אותו מחדש.

✈️ טיול
פותח טיול עם תאריכים ותקציב נפרד. בתאריכי הטיול כל רשומה נכנסת לטיול.
בזמן טיול: 'טיול' מציג סיכום מול התקציב, 'ראשי' עובר לסביבה הראשית ו'חזרה לטיול' חוזר.

❓ עזרה
מציג את ההודעה הזאת שוב."""


def format_trip_prefix(trip) -> str:
    """הסימון שמופיע בתחילת כל הודעה כשהמשתמש בסביבת טיול."""
    return f"✈️ *{trip.name}*\n"


def format_trip_summary(summary: dict, include_name: bool = False) -> str:
    from datetime import date

    start = date.fromisoformat(summary["start_date"])
    end = date.fromisoformat(summary["end_date"])
    expenses_total = summary.get("expenses_total", 0)
    budget = summary.get("budget")
    categories = summary.get("categories", [])

    lines = [
        f"📊 סיכום טיול{' ' + summary['name'] if include_name else ''} · {start.day}/{start.month}–{end.day}/{end.month}",
    ]
    if summary.get("current_day"):
        lines.append(f"📅 יום {summary['current_day']} מתוך {summary['total_days']}")
    lines.append("")

    if budget:
        percent = summary.get("used_percent") or 0
        remaining = summary.get("remaining") or 0
        lines.append(
            f"💸 הוצאות: {format_short_amount(expenses_total)} ₪ מתוך {format_short_amount(budget)} ₪ ({percent:.0f}%)"
        )
        if remaining >= 0:
            lines.append(f"🟢 נשאר: {format_short_amount(round(remaining, 2))} ₪")
        else:
            lines.append(f"🔴 חריגה: {format_short_amount(round(-remaining, 2))} ₪")
    else:
        lines.append(f"💸 הוצאות: {format_short_amount(expenses_total)} ₪")

    if categories:
        lines.append("")
        for item in categories:
            emoji = get_category_emoji(item["category"])
            lines.append(f"{emoji} {item['category']}: {format_short_amount(item['amount'])} ₪")

    return "\n".join(lines)


def format_trip_created_message(trip, is_active_now: bool) -> str:
    lines = [
        f"✈️ הטיול '{trip.name}' נוצר!",
        f"📅 {trip.start_date.day}/{trip.start_date.month}/{trip.start_date.year} – {trip.end_date.day}/{trip.end_date.month}/{trip.end_date.year}",
    ]
    if trip.budget:
        lines.append(f"💰 תקציב: {format_short_amount(trip.budget)} ₪")
    lines.append("")
    if is_active_now:
        lines.append("מעכשיו כל רשומה שתשלח נכנסת לטיול.")
    else:
        lines.append("בתאריכי הטיול כל רשומה שתשלח תיכנס לטיול אוטומטית.")
    lines.append("'ראשי' עובר לסביבה הראשית, 'טיול' מציג סיכום.")
    return "\n".join(lines)
