"""Warnings refer to the distributed binary, regardless of upstream licensing."""

import html

MIR_PAY = "ru.nspk.mirpay"


def localized(en, ru):
    return {"en-US": en, "ru": ru}


def feature(name, ru_name, description, ru_description):
    return {"name": localized(name, ru_name), "description": localized(description, ru_description)}


FEATURES = {
    "ClosedSourceBuild": feature(
        "Treat as closed source",
        "Считайте код закрытым",
        "GoyimStore has not verified that this RuStore APK matches its source, even if the source is public.",
        "GoyimStore не проверял соответствие APK из RuStore исходному коду, даже если он опубликован.",
    ),
    "UnreviewedBuild": feature(
        "Potentially harmful",
        "Возможен вредоносный код",
        "This app may contain malicious code. A valid signature identifies the signing key and does not guarantee safety.",
        "Приложение может содержать вредоносный код. Цифровая подпись подтверждает ключ подписи, но не гарантирует безопасность.",
    ),
    "SensitivePermissions": feature(
        "Sensitive permissions",
        "Чувствительные разрешения",
        "The APK declares permissions that may affect your privacy or device security. Review each request.",
        "APK запрашивает разрешения, которые могут затронуть конфиденциальность или безопасность устройства. Проверяйте каждый запрос.",
    ),
    "UpstreamNonFree": feature(
        "Proprietary app",
        "Проприетарное приложение",
        "The publisher distributes this app under a proprietary license.",
        "Разработчик распространяет приложение по проприетарной лицензии.",
    ),
    "NonFreeNet": feature(
        "Proprietary network service",
        "Закрытый сетевой сервис",
        "The app depends on a proprietary network service.",
        "Для работы приложения требуется закрытый сетевой сервис.",
    ),
}

# A manifest declaration alone is never evidence of tracking, malware, or
# exploitation. Name what the app actually declares so users can decide.
SENSITIVE = {
    "ACCESS_FINE_LOCATION": ("precise location", "точная геолокация"),
    "ACCESS_BACKGROUND_LOCATION": ("background location", "фоновая геолокация"),
    "CAMERA": ("camera", "камера"),
    "RECORD_AUDIO": ("microphone", "микрофон"),
    "READ_CONTACTS": ("contacts", "контакты"),
    "READ_SMS": ("SMS", "чтение SMS"),
    "SEND_SMS": ("sending SMS", "отправка SMS"),
    "READ_CALL_LOG": ("call log", "журнал вызовов"),
    "READ_PHONE_STATE": ("phone state", "состояние телефона"),
    "MANAGE_EXTERNAL_STORAGE": ("all files", "все файлы"),
    "SYSTEM_ALERT_WINDOW": ("display over other apps", "показ поверх других приложений"),
    "REQUEST_INSTALL_PACKAGES": ("request app installation", "запрос установки приложений"),
    "QUERY_ALL_PACKAGES": ("installed apps", "установленные приложения"),
    "ACCESS_ADSERVICES_AD_ID": ("advertising ID", "рекламный идентификатор"),
}


def warnings_for(package, permissions=()):
    tags = ["ClosedSourceBuild", "UnreviewedBuild"]
    if package == MIR_PAY:
        # https://pay.mironline.ru/docs/license_agreement.html
        tags += ["UpstreamNonFree", "NonFreeNet"]
    result = {tag: FEATURES[tag]["description"] for tag in tags}
    declared = {name for name, _ in permissions}
    sensitive = [
        titles for name, titles in SENSITIVE.items() if "android.permission." + name in declared
    ]
    if sensitive:
        result["SensitivePermissions"] = localized(
            "Declared access includes " + ", ".join(t[0] for t in sensitive) + ".",
            "Заявленные разрешения включают следующие возможности — "
            + ", ".join(t[1] for t in sensitive)
            + ".",
        )
    return result


def warned_description(package, description, permissions):
    features = warnings_for(package, permissions)
    result = {}
    for locale, title in FEATURES["ClosedSourceBuild"]["name"].items():
        text = " ".join(reason[locale] for reason in features.values())
        result[locale] = (
            f"<p><b>{title}.</b> {html.escape(text)}</p>"
            f"<p>{html.escape(description).replace(chr(10), '<br>')}</p>"
        )
    return result
