"""Integration readiness is distinct from enabled switches and actual run results."""
CHECKED_ON = "2026-12-22"
PROFILES = {
    "https://xarid.uzex.uz": ("access_issue","При проверке 22.12.2026: HTTP 503 для robots.txt, API торгов HTTP 403. Часть аукционов через TenderInfo."),
    "https://etender.uzex.uz": ("ready","Прямой публичный интерфейс Etender: тендеры и отборы. Проверен без токена. Ограниченная проверка подробностей; нужна приёмка с VPS."),
    "https://xt-xarid.uz": ("ready","Публичные списки Hayot: 5 видов процедур, ограниченная глубина. Статусы проверяются на площадке."),
    "https://tender.mc.uz": ("needs_channel","robots.txt перенаправляет запрос; прямой канал не подтверждён."),
    "https://xarid.mf.uz": ("access_issue","При проверке robots.txt: HTTP 503."),
    "https://cooperation.uz": ("access_issue","При проверке robots.txt: HTTP 503."),
    "https://tender-xarid.ebirja.uz/tender": ("access_issue","При проверке robots.txt: HTTP 503. Косвенный ограниченный сбор через TenderInfo: карточки E-Birja из тематических списков. Прямого адаптера пока нет."),
    "https://ekoplatforma.uz": ("access_issue","При проверке robots.txt: HTTP 503."),
    "https://agro.uzex.uz": ("access_issue","При проверке robots.txt: HTTP 503."),
    "https://farma.xarid.uz": ("access_issue","При проверке robots.txt: HTTP 503."),
    "https://uzex.uz": ("needs_channel","Биржевые предложения на продажу нельзя автоматически считать закупками покупателей. Нужен источник закупочных заявок."),
    "https://tendex.uz": ("permission","Оферта запрещает массовую автоматическую выгрузку. Требуется разрешённый канал интеграции."),
    "https://tenderinfo.uz": ("limited","Открытые карточки: UZEX, Hayot, E-Birja и тематические списки. Сроки и ссылки из агрегатора; охват неполный."),
    "https://tanlo.uz": ("limited","Открытые HTML-списки промышленного оборудования, транспорта, строительства и энергетики. Только Узбекистан, неполный охват; /api/ и платные функции не используются."),
    "https://uztender.com": ("licensed","Отложено по решению владельца. Только официальный API/разрешённый экспорт, без парсинга. Платная подписка не подключена."),
    "https://tender.asia": ("js_only","Только закупки Узбекистана. Карточки загружаются JavaScript; разрешённый источник данных не подтверждён."),
    "https://projects.worldbank.org": ("ready","Официальный API уведомлений; строго только закупки Узбекистана."),
}


APPROVED_SOURCE_URLS = frozenset(PROFILES)


def source_profile(source):
    state,note=PROFILES.get(source["url"],("needs_channel","Разрешённый канал данных пока не проверен."))
    return {"integration_state":state,"integration_note":note,"integration_checked_on":CHECKED_ON if source["url"] in PROFILES else None}
