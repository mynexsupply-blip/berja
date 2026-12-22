"""Integration readiness is distinct from enabled switches and actual run results."""
CHECKED_ON = "2026-12-22"
PROFILES = {
    "https://xarid.uzex.uz": ("limited","Прямой read-only API UZEX Xarid: GetLots/GetLot, до 1800 строк списка и 40 карточек за запуск. Endpoint подтверждён по действующей автоматизации Tender Radar; проверка API, robots.txt, лимитов и результата на VPS ещё нужна."),
    "https://etender.uzex.uz": ("ready","Прямой публичный интерфейс Etender: тендеры и отборы. Проверен без токена. Ограниченная проверка подробностей; нужна приёмка с VPS."),
    "https://xt-xarid.uz": ("ready","Публичные списки Hayot: 5 видов процедур, ограниченная глубина. Статусы проверяются на площадке."),
    "https://tender.mc.uz": ("ready","Прямой публичный JSON-список активных лотов Shaffof Xarid; подтверждён без авторизации. Резервный канал через TenderInfo. Проверка с VPS необходима."),
    "https://xarid.mf.uz": ("access_issue","Старый адрес при проверке вернул HTTP 503. Новый специальный портал Агентства недоступен из среды (403); соответствие источников не подтверждено, отдельная площадка не добавлена."),
    "https://cooperation.uz": ("access_issue","Оператор объявил новую версию new.cooperation.uz; оба адреса вернули HTTP 503 для robots.txt. Прямой сбор не подключён."),
    "https://tender-xarid.ebirja.uz/tender": ("limited","Отдельный ограниченный канал E-Birja через отдельный список оператора и тематические списки TenderInfo. Прямой доступ не подтверждён; карточки общие с TenderInfo."),
    "https://ekoplatforma.uz": ("access_issue","При проверке robots.txt: HTTP 503."),
    "https://agro.uzex.uz": ("access_issue","При проверке robots.txt: HTTP 503."),
    "https://farma.xarid.uz": ("access_issue","При проверке robots.txt: HTTP 503."),
    "https://uzex.uz": ("needs_channel","Биржевые предложения на продажу нельзя автоматически считать закупками покупателей. Нужен источник закупочных заявок."),
    "https://tendex.uz": ("permission","Оферта запрещает массовую автоматическую выгрузку. Требуется разрешённый канал интеграции."),
    "https://tenderinfo.uz": ("limited","Открытые карточки: UZEX, Hayot, E-Birja, Tender MC и тематические списки. Сроки и ссылки из агрегатора; охват неполный."),
    "https://tanlo.uz": ("limited","Открытые HTML-списки промышленного оборудования, транспорта, строительства и энергетики. Только Узбекистан, неполный охват; /api/ и платные функции не используются."),
    "https://uztender.com": ("licensed","Отложено по решению владельца. Только официальный API/разрешённый экспорт, без парсинга. Платная подписка не подключена."),
    "https://tender.asia": ("js_only","Только закупки Узбекистана. Карточки загружаются JavaScript; разрешённый источник данных не подтверждён."),
    "https://projects.worldbank.org": ("ready","Официальный API уведомлений; строго только закупки Узбекистана."),
}


APPROVED_SOURCE_URLS = frozenset(PROFILES)
# Officially announced changes of address, not additional registry entries.
OFFICIAL_SUCCESSORS = {
    "https://tender.mc.uz": "https://shaffofxarid.uz",
    "https://cooperation.uz": "https://new.cooperation.uz",
}


def source_profile(source):
    state,note=PROFILES.get(source["url"],("needs_channel","Разрешённый канал данных пока не проверен."))
    return {"integration_state":state,"integration_note":note,"integration_checked_on":CHECKED_ON if source["url"] in PROFILES else None,
            "official_successor_url":OFFICIAL_SUCCESSORS.get(source["url"])}
