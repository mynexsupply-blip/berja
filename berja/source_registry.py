"""Integration readiness is distinct from enabled switches and actual run results."""
CHECKED_ON = "2026-12-22"
PROFILES = {
    "https://xarid.uzex.uz": ("needs_channel","robots.txt вернул HTML. Прямой канал не подтверждён; часть аукционов доступна через TenderInfo."),
    "https://etender.uzex.uz": ("js_only","Открывается JavaScript-оболочка. Часть тендеров доступна через TenderInfo; нужен прямой разрешённый API."),
    "https://xt-xarid.uz": ("ready","Публичные списки Hayot: 5 видов процедур, ограниченная глубина. Статусы проверяются на площадке."),
    "https://tender.mc.uz": ("needs_channel","robots.txt перенаправляет запрос; прямой канал не подтверждён."),
    "https://xarid.mf.uz": ("access_issue","При проверке robots.txt: HTTP 503. Дополнительно зарегистрирован Xarid ICPPA."),
    "https://xarid.icppa.uz": ("access_issue","Информационный портал госзакупок. При проверке robots.txt: HTTP 403."),
    "https://cooperation.uz": ("access_issue","При проверке robots.txt: HTTP 503."),
    "https://new.cooperation.uz": ("access_issue","При проверке robots.txt: HTTP 503."),
    "https://tender-xarid.ebirja.uz/tender": ("access_issue","При проверке robots.txt: HTTP 503. Некоторые карточки доступны через TenderInfo."),
    "https://ekoplatforma.uz": ("access_issue","При проверке robots.txt: HTTP 503."),
    "https://agro.uzex.uz": ("access_issue","При проверке robots.txt: HTTP 503."),
    "https://farma.xarid.uz": ("access_issue","При проверке robots.txt: HTTP 503."),
    "https://uzex.uz": ("needs_channel","Биржевые предложения на продажу нельзя автоматически считать закупками покупателей. Нужен источник закупочных заявок."),
    "https://tendex.uz": ("permission","Оферта запрещает массовую автоматическую выгрузку. Требуется разрешённый канал интеграции."),
    "https://tenderinfo.uz": ("limited","Открытые карточки: UZEX, Hayot и тематические списки. Сроки и ссылки из агрегатора; охват неполный."),
    "https://tanlo.uz": ("needs_channel","Разрешённый публичный API или экспорт не подтверждён."),
    "https://uztender.com": ("licensed","Документированный API на тарифе Бизнес. Токен и разрешённый доступ необходимы; адаптер не подключён."),
    "https://tender.asia": ("js_only","Карточки загружаются JavaScript; разрешённый источник данных не подтверждён."),
    "https://projects.worldbank.org": ("ready","Официальный API уведомлений; отбор закупок Узбекистана."),
    "https://www.adb.org": ("access_issue","При проверке robots.txt: HTTP 403. Нужен разрешённый канал данных АБР."),
    "https://www.aiib.org": ("limited","Официальная RSS-лента последних объявлений Узбекистана; без полного архива и срока подачи."),
    "https://bidsfactory.com": ("permission","Для автоматизированного копирования требуется согласованный доступ по правилам сервиса."),
}


def source_profile(source):
    state,note=PROFILES.get(source["url"],("needs_channel","Разрешённый канал данных пока не проверен."))
    return {"integration_state":state,"integration_note":note,"integration_checked_on":CHECKED_ON if source["url"] in PROFILES else None}
