"""Integration readiness is distinct from enabled switches and actual run results."""
from urllib.parse import urlencode

WB_API = "https://search.worldbank.org/api/procnotices"
# Exact World Bank country labels and independent registry URLs. Do not take
# arbitrary query parameters from the source or user.
WB_REGIONAL_SOURCES = {
    WB_API + "?" + urlencode({"format":"json","project_ctry_name":country}):country
    for country in ("Kazakhstan", "Kyrgyz Republic", "Tajikistan", "Turkmenistan")
}
WB_COUNTRIES = {"Uzbekistan", *WB_REGIONAL_SOURCES.values()}

CHECKED_ON = "2026-12-22"
PROFILES = {
    "https://xarid.uzex.uz": ("access_issue","При проверке 22.12.2026: HTTP 503 для robots.txt, API торгов HTTP 403. Часть аукционов через TenderInfo."),
    "https://etender.uzex.uz": ("ready","Прямой публичный интерфейс Etender: тендеры и отборы. Проверен без токена. Ограниченная проверка подробностей; нужна приёмка с VPS."),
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
    "https://uztender.com": ("licensed","Отложено по решению владельца. Только официальный API/разрешённый экспорт, без парсинга. Платная подписка не подключена."),
    "https://tender.asia": ("js_only","Карточки загружаются JavaScript; разрешённый источник данных не подтверждён."),
    "https://projects.worldbank.org": ("ready","Официальный API уведомлений; отбор закупок Узбекистана."),
    "https://www.adb.org": ("access_issue","При проверке robots.txt: HTTP 403. Нужен разрешённый канал данных АБР."),
    "https://www.aiib.org": ("limited","Официальная RSS-лента последних объявлений Узбекистана; без полного архива и срока подачи."),
    **{url: ("limited", "Официальный API World Bank, отдельная выборка: " + country +
             ". Код реализован; нужен контрольный сбор с VPS. Только проекты банка, не все госзакупки страны.")
       for url,country in WB_REGIONAL_SOURCES.items()},
    "https://goszakup.gov.kz": ("permission","Официальные унифицированные сервисы открытых данных требуют токен МФ РК (ows.goszakup.gov.kz/help/). Пока ручной импорт."),
    "https://zakup.sk.kz": ("needs_channel","Закупки группы Самрук-Қазына. Требуется подтверждённый канал для разработчиков; пока ручной импорт."),
    "https://zakupki.gov.kg": ("needs_channel","Единая платформа государственных закупок. Для нового портала требуется подтверждённый канал; исторический OCDS-архив не актуален."),
    "https://eprocurement.gov.tj": ("needs_channel","Официальный портал государственных закупок. Разрешённый автоматический канал не подтверждён."),
    "https://ecepp.ebrd.com": ("needs_channel","Официальная площадка проектных закупок ЕБРР; нужен подтверждённый автоматический канал."),
    "https://bidsfactory.com": ("permission","Для автоматизированного копирования требуется согласованный доступ по правилам сервиса."),
}


def source_profile(source):
    state,note=PROFILES.get(source["url"],("needs_channel","Разрешённый канал данных пока не проверен."))
    return {"integration_state":state,"integration_note":note,"integration_checked_on":CHECKED_ON if source["url"] in PROFILES else None}
