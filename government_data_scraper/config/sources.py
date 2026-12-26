"""Source registry for Nepalese government notices and scholarship portals.

Adding a source should normally only require a :class:`SourceConfig` entry in
``SOURCES``:

* Municipalities and ministries on the shared Nepali government CMS use the
  configurable ``cms`` adapter with a category listing URL.
* Other server-rendered listings use the configurable ``html`` adapter.
* Curated scholarship/portal pages are modelled as configured ``page`` entries
  (one configured URL becomes one record with the standard notice schema).
* A small number of structurally unique sites (KMC, LMC, MOLJPA) keep a
  dedicated adapter.

The collector, HTTP client, HTML extractor and document extraction engine are
source-agnostic. This module contains no hard-coded notice text.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit


@dataclass(frozen=True)
class SourceConfig:
    """Configuration for one notice source.

    ``settings`` contains website-specific extraction settings. Keeping these
    values here (instead of in adapter code) makes selector changes possible
    without touching the generic extraction pipeline.
    """

    key: str
    name: str
    base_url: str
    listing_url: str
    adapter: str
    settings: dict[str, Any] = field(default_factory=dict)
    category: str = "government"
    country: str | None = "Nepal"

    def setting(self, name: str, default: Any = None) -> Any:
        """Return one website-specific setting."""

        return self.settings.get(name, default)


# The LMC URL is intentionally stored as the human-readable Unicode IRI from
# the source specification. requests/urllib3 percent-encodes it when sending.
KMC = SourceConfig(
    key="kmc",
    name="Kathmandu Metropolitan City",
    base_url="https://kathmandu.gov.np",
    listing_url="https://kathmandu.gov.np/en/notices",
    adapter="kmc",
    settings={
        # KMC paginates with ?page=N and renders 20 notice cards per page.
        "pagination_param": "page",
        "page_size": 20,
        "notice_path_prefix": "/en/notices/",
        "title_selectors": ["article header h1", "h1"],
        "content_selectors": [
            "div[aria-label='Notice content']",
            "div.prose",
        ],
        "attachment_selectors": [
            "div[aria-label='Attachments'] a[href]",
            "div[aria-label='Notice content'] a[href]",
            "div[aria-label='Notice content'] img",
        ],
    },
    category="municipality",
    country="Nepal",
)

LMC = SourceConfig(
    key="lmc",
    name="Lalitpur Metropolitan City",
    base_url="https://lmc.gov.np",
    listing_url="https://lmc.gov.np/en/category/सूचना-तथा-समाचार/",
    adapter="lmc",
    settings={
        # LMC lists all notices in one server-rendered Ninja Tables table.
        "table_selector": "div.lmc-notice-table table",
        "title_selectors": ["#main-content h1"],
        "content_selectors": ["#main-content"],
        "content_attachment_selectors": [
            "#main-content a[href]",
            "#main-content img",
        ],
        # Fallback indices are only used if the table's header row changes.
        "table_column_fallbacks": {
            "title": 1,
            "date": 3,
            "file": 4,
            "image": 5,
            "post": 6,
        },
    },
    category="municipality",
    country="Nepal",
)


# ---------------------------------------------------------------------------
# Catalog builders
# ---------------------------------------------------------------------------
def _cms_source(
    key: str,
    name: str,
    base_url: str,
    listing_path: str = "/category/news-notice/",
    *,
    category: str = "municipality",
    settings: dict[str, Any] | None = None,
) -> SourceConfig:
    base = base_url.rstrip("/")
    if listing_path.startswith("http"):
        listing_url = listing_path
    else:
        listing_url = base + "/" + listing_path.lstrip("/")
    return SourceConfig(
        key=key,
        name=name,
        base_url=base,
        listing_url=listing_url,
        adapter="cms",
        settings=dict(settings or {}),
        category=category,
        country="Nepal",
    )


def _page_source(
    key: str,
    name: str,
    entries: list[str | dict[str, str]],
    *,
    country: str,
    category: str = "scholarship",
    settings: dict[str, Any] | None = None,
) -> SourceConfig:
    normalized: list[dict[str, str]] = []
    for entry in entries:
        if isinstance(entry, str):
            normalized.append({"url": entry})
        else:
            normalized.append(dict(entry))
    first_url = normalized[0]["url"]
    parts = urlsplit(first_url)
    base_url = f"{parts.scheme}://{parts.netloc}"
    merged_settings: dict[str, Any] = {
        "entries": normalized,
        "title_selectors": [
            "main h1",
            "article h1",
            "h1",
            "meta[property='og:title']",
            "meta[name='title']",
        ],
        "content_selectors": [
            "main",
            "article",
            "[role='main']",
            "#main-content",
            ".entry-content",
        ],
        "attachment_selectors": [
            "main a[href]",
            "article a[href]",
            "[role='main'] a[href]",
            "#main-content a[href]",
            ".entry-content a[href]",
        ],
    }
    if settings:
        merged_settings.update(settings)
    return SourceConfig(
        key=key,
        name=name,
        base_url=base_url,
        listing_url=first_url,
        adapter="page",
        settings=merged_settings,
        category=category,
        country=country,
    )


# ---------------------------------------------------------------------------
# 20 additional Nepali municipalities (live-verified, reachable)
# ---------------------------------------------------------------------------
_MUNICIPALITY_CMS: tuple[tuple[str, str, str], ...] = (
    ("pokhara", "Pokhara Metropolitan City", "https://pokharamun.gov.np"),
    ("biratnagar", "Biratnagar Metropolitan City", "https://biratnagarmun.gov.np"),
    ("birgunj", "Birgunj Metropolitan City", "https://birgunjmun.gov.np"),
    ("itahari", "Itahari Sub-Metropolitan City", "https://itaharimun.gov.np"),
    ("hetauda", "Hetauda Sub-Metropolitan City", "https://hetaudamun.gov.np"),
    ("butwal", "Butwal Sub-Metropolitan City", "https://butwalmun.gov.np"),
    ("ghorahi", "Ghorahi Sub-Metropolitan City", "https://ghorahimun.gov.np"),
    ("dhangadhi", "Dhangadhi Sub-Metropolitan City", "https://dhangadhimun.gov.np"),
    ("nepalgunj", "Nepalgunj Sub-Metropolitan City", "https://nepalgunjmun.gov.np"),
    ("dhulikhel", "Dhulikhel Municipality", "https://dhulikhelmun.gov.np"),
    ("banepa", "Banepa Municipality", "https://banepamun.gov.np"),
    ("tansen", "Tansen Municipality", "https://tansenmun.gov.np"),
    ("damak", "Damak Municipality", "https://damakmun.gov.np"),
    ("birtamod", "Birtamod Municipality", "https://birtamodmun.gov.np"),
    ("mechinagar", "Mechinagar Municipality", "https://mechinagarmun.gov.np"),
    ("kalaiya", "Kalaiya Sub-Metropolitan City", "https://kalaiyamun.gov.np"),
    (
        "budhanilkantha",
        "Budhanilkantha Municipality",
        "https://budhanilkanthamun.gov.np",
    ),
    ("tokha", "Tokha Municipality", "https://tokhamun.gov.np"),
    ("chandragiri", "Chandragiri Municipality", "https://chandragirimun.gov.np"),
    ("bhaktapur", "Bhaktapur Municipality", "https://bhaktapurmun.gov.np"),
    ("bidur", "Bidur Municipality", "https://bidurmun.gov.np"),
    ("waling", "Waling Municipality", "https://walingmun.gov.np"),
    ("trishuli", "Trishuli Municipality", "https://trishulimun.gov.np"),
    ("ilam", "Ilam Municipality", "https://ilammun.gov.np"),
    ("dhankuta", "Dhankuta Municipality", "https://dhankutamun.gov.np"),
)

KIRTIPUR = SourceConfig(
    key="kirtipur",
    name="Kirtipur Municipality",
    base_url="https://kirtipurmun.gov.np",
    listing_url="https://kirtipurmun.gov.np/announcements",
    adapter="html",
    settings={
        "item_selector": ".grid-item",
        "link_selector": "a[href]",
        "notice_url_regex": r"/announcements/[^/?#]+",
        "title_selector": "h2",
        "date_selector": ".fw-text-muted",
        "pagination_param": "page",
        "title_selectors": ["article h2", "article h1", "h1"],
        "content_selectors": ["article.col-span-12", "main article", "main"],
        "date_selectors": ["article p.italic", "article .italic"],
        "date_label_prefixes": [
            "Last Updated. :",
            "Last Updated :",
            "Last Updated:",
        ],
        "attachment_selectors": [
            "article.col-span-12 > figure a[href]",
            "article.fw-editor a[href]",
            "article.fw-editor img",
        ],
    },
    category="municipality",
    country="Nepal",
)


# ---------------------------------------------------------------------------
# Reachable federal ministries / constitutional bodies
# ---------------------------------------------------------------------------
_MINISTRY_CMS: tuple[tuple[str, str, str, str], ...] = (
    ("opmcm", "Office of the Prime Minister and Council of Ministers", "https://opmcm.gov.np", "/category/notice/"),
    ("mod", "Ministry of Defence", "https://mod.gov.np", "/category/1306/"),
    ("mofa", "Ministry of Foreign Affairs", "https://mofa.gov.np", "/category/information/"),
    ("moest", "Ministry of Education and Science and Technology", "https://moest.gov.np", "/"),
    ("moald", "Ministry of Agriculture and Livestock Development", "https://moald.gov.np", "/category/information-centre/"),
    ("mohp", "Ministry of Health and Population", "https://mohp.gov.np", "/category/media-center/"),
    ("moics", "Ministry of Industry, Commerce and Supplies", "https://moics.gov.np", "/category/information/"),
    ("tourism", "Ministry of Culture, Tourism and Civil Aviation", "https://tourism.gov.np", "/category/News/"),
    ("moyle", "Ministry of Labour, Employment and Social Security", "https://moyle.gov.np", "/category/1984/"),
    ("mof", "Ministry of Finance", "https://mof.gov.np", "/category/other-publication/"),
    ("moic", "Ministry of Communication and Information Technology", "https://moic.gov.np", "/category/243/"),
    ("molcfaga", "Ministry of Land Management, Cooperatives and Poverty Alleviation", "https://molcfaga.gov.np", "/category/notices/"),
    ("moid", "Ministry of Physical Infrastructure and Transport", "https://moid.gov.np", "/category/notifications/"),
    ("moys", "Ministry of Youth and Sports", "https://moys.gov.np", "/"),
    ("moud", "Ministry of Urban Development", "https://moud.gov.np", "/category/notices/"),
    ("mowcsc", "Ministry of Women, Children and Senior Citizens", "https://mowcsc.gov.np", "/"),
)

MOHA = SourceConfig(
    key="moha",
    name="Ministry of Home Affairs",
    base_url="https://moha.gov.np",
    listing_url="https://moha.gov.np/page/notice",
    adapter="html",
    settings={
        # /page/notice renders a disclosure table with /post/<slug> records.
        "item_selector": "table tr",
        "link_selector": "a[href*='/post/']",
        "notice_url_regex": r"/post/[^/?#]+$",
        "title_selector": "h6",
        "date_selector": "td:first-child",
        "attachment_selector": "a[href]",
        "pagination_param": "page",
        "title_selectors": ["h1#main-heading", ".page_content h1", "h1"],
        "content_selectors": [".page_content"],
        "date_selectors": [".page_content .hstack span:last-child"],
        "attachment_selectors": [
            ".page_content a[href]",
            ".page_content img",
        ],
        "exclude_selectors": ["button"],
        "date_label_prefixes": [],
    },
    category="ministry",
    country="Nepal",
)

MOLJPA = SourceConfig(
    key="moljpa",
    name="Ministry of Law, Justice and Parliamentary Affairs",
    base_url="https://moljpa.gov.np",
    listing_url="https://moljpa.gov.np/notice",
    adapter="moljpa",
    settings={},
    category="ministry",
    country="Nepal",
)


# ---------------------------------------------------------------------------
# Curated scholarship portals and universities (live-verified reachable pages)
# ---------------------------------------------------------------------------
_INDIA_SCHOLARSHIPS: tuple[SourceConfig, ...] = (
    _page_source(
        "in_iccr",
        "Indian Council for Cultural Relations (ICCR) Scholarships",
        [
            "https://iccr.gov.in/academics/scholarships/iccr-scholarship/iccr-scholarship-schemes",
            "https://iccr.gov.in/iccr-scholarship/indian-council-cultural-relations-scholarship",
        ],
        country="India",
        settings={
            "attachment_selectors": [
                "main a[href]",
                "article a[href]",
                "a[href]",
            ],
        },
    ),
    _page_source(
        "in_nsp",
        "National Scholarship Portal (Government of India)",
        ["https://scholarships.gov.in/"],
        country="India",
    ),
    _page_source(
        "in_iitb",
        "IIT Bombay – Academic Office Scholarships",
        ["https://acad.iitb.ac.in/ug-scholarships"],
        country="India",
    ),
    _page_source(
        "in_iitd",
        "IIT Delhi – Financial Assistance",
        ["https://academics.iitd.ac.in/financial-assistance/"],
        country="India",
        settings={
            "content_selectors": [
                "#content.site-content",
                "#content",
                "main",
                "article",
            ],
        },
    ),
    _page_source(
        "in_iitm",
        "IIT Madras – Scholarships and Financial Assistance",
        [
            "https://www.iitm.ac.in/academics/academic-services/scholarships-and-financial-assistance"
        ],
        country="India",
    ),
    _page_source(
        "in_du",
        "University of Delhi – Opportunities / Scholarships",
        ["https://www.du.ac.in/?page=opportunities-scholarships"],
        country="India",
        settings={
            "content_selectors": [
                ".main-body.generic",
                ".col-lg-9.generic",
                "main",
                "article",
            ],
        },
    ),
    _page_source(
        "in_jnu",
        "Jawaharlal Nehru University – Fellowships and Financial Aid",
        [
            "https://jnu.ac.in/content/fellowshipsscholarships",
            "https://jnu.ac.in/financial-aid",
        ],
        country="India",
        settings={
            "content_selectors": [
                ".region-content",
                ".sec2bx1",
                "main",
                "article",
            ],
        },
    ),
)

_CHINA_SCHOLARSHIPS: tuple[SourceConfig, ...] = (
    _page_source(
        "cn_embassy_edu",
        "Embassy of China in Nepal – Education / Study in China",
        ["https://np.china-embassy.gov.cn/eng/Education/"],
        country="China",
        settings={
            "content_selectors": ["#document_article", "#content", "article", "main"],
        },
    ),
    _page_source(
        "cn_pku",
        "Peking University – International Student Scholarships",
        [
            "https://isd.pku.edu.cn/en/scholarship.php",
            "https://isd.pku.edu.cn/en/detail.php?id=525",
        ],
        country="China",
        settings={
            "content_selectors": [
                "div.article-cont",
                "div.x-container",
                "article",
                "main",
            ],
        },
    ),
    _page_source(
        "cn_tsinghua",
        "Tsinghua University – Financial Aid and Scholarships",
        [
            "https://www.tsinghua.edu.cn/en/Admissions/International_Students1/Financial_Aid.htm",
            "https://yz.tsinghua.edu.cn/en/Financial_Aid/Scholarship_Application.htm",
        ],
        country="China",
        settings={
            "content_selectors": [
                ".yc.fr",
                ".application",
                ".page-container",
                "article",
                "main",
            ],
        },
    ),
    _page_source(
        "cn_zju",
        "Zhejiang University – Scholarships for International Students",
        ["https://iczu.zju.edu.cn/admissionsen/2022/0530/c69002a2590795/page.htm"],
        country="China",
        settings={
            "content_selectors": [
                ".col_news_list",
                ".entry",
                "article",
                "main",
            ],
        },
    ),
    _page_source(
        "cn_fudan",
        "Fudan University – International Students Office Scholarships",
        [
            "https://iso.fudan.edu.cn/isoenglish/51337/list.htm",
            "https://iso.fudan.edu.cn/isoenglish/16210/list.htm",
        ],
        country="China",
        settings={
            "content_selectors": [
                "div.col_news",
                "div.col_news_con",
                "article",
                "main",
            ],
        },
    ),
)

_GERMANY_SCHOLARSHIPS: tuple[SourceConfig, ...] = (
    _page_source(
        "de_deutschlandstipendium",
        "Deutschlandstipendium (German Federal Ministry of Education)",
        [
            "https://www.deutschlandstipendium.de/deutschlandstipendium/en/home/home_node.html"
        ],
        country="Germany",
        settings={
            "content_selectors": ["#content", ".s-richtext", "main", "article"],
        },
    ),
    _page_source(
        "de_tum",
        "Technical University of Munich – Scholarships and Financial Aid",
        ["https://www.tum.de/en/studies/fees-and-financial-aid/scholarships"],
        country="Germany",
    ),
    _page_source(
        "de_lmu",
        "LMU Munich – Scholarships for International Students",
        [
            "https://www.lmu.de/en/workspace-for-students/student-support-services/finance-your-studies/scholarships/scholarships-for-international-students/"
        ],
        country="Germany",
    ),
    _page_source(
        "de_heidelberg",
        "Heidelberg University – Scholarships for Students",
        [
            "https://www.uni-heidelberg.de/en/study/management-of-studies/funding-of-studies/scholarships-for-students"
        ],
        country="Germany",
    ),
    _page_source(
        "de_rwth",
        "RWTH Aachen University – Degree Completion Scholarships",
        ["https://www.rwth-aachen.de/go/id/bdlw?lidx=1"],
        country="Germany",
    ),
    _page_source(
        "de_tu_berlin",
        "TU Berlin – Scholarships and Funding for International Students",
        [
            "https://www.tu.berlin/en/international/students-1/international-students/international-degree-seeking-students/scholarships-and-other-funding-for-international-students"
        ],
        country="Germany",
    ),
    _page_source(
        "de_fu_berlin",
        "Freie Universität Berlin – Deutschlandstipendium",
        [
            "https://www.fu-berlin.de/en/sites/deutschlandstipendium/wie-es-funktioniert/index.html"
        ],
        country="Germany",
    ),
)

_US_SCHOLARSHIPS: tuple[SourceConfig, ...] = (
    _page_source(
        "us_fulbright",
        "Fulbright Program – Foreign Student and Program Pages",
        [
            "https://foreign.fulbrightonline.org/",
            "https://fulbrightprogram.org/",
        ],
        country="United States",
    ),
    _page_source(
        "us_embassy_nepal",
        "U.S. Embassy in Nepal – Education and Exchanges",
        ["https://np.usembassy.gov/education/"],
        country="United States",
    ),
    _page_source(
        "us_harvard",
        "Harvard College – Financial Aid",
        ["https://college.harvard.edu/financial-aid"],
        country="United States",
    ),
    _page_source(
        "us_mit",
        "MIT – Financial Aid for International Students",
        [
            "https://sfs.mit.edu/undergraduate-students/apply-for-aid/international/"
        ],
        country="United States",
    ),
    _page_source(
        "us_columbia",
        "Columbia University – International Financial Aid",
        ["https://undergrad.admissions.columbia.edu/apply/international/aid"],
        country="United States",
    ),
    _page_source(
        "us_yale",
        "Yale University – Undergraduate Financial Aid",
        ["https://finaid.yale.edu/apply/prospective"],
        country="United States",
    ),
    _page_source(
        "us_princeton",
        "Princeton University – International Students and Financial Aid",
        ["https://admission.princeton.edu/apply/international-students"],
        country="United States",
    ),
    _page_source(
        "us_berkeley",
        "UC Berkeley – Financial Aid and Scholarships",
        ["https://financialaid.berkeley.edu/apply-now/apply-for-aid/"],
        country="United States",
        settings={
            "content_selectors": ["#content.site-content", "main", "article"],
        },
    ),
)


def _build_sources() -> dict[str, SourceConfig]:
    sources: list[SourceConfig] = [KMC, LMC]
    for key, name, base_url in _MUNICIPALITY_CMS:
        sources.append(_cms_source(key, name, base_url))
    sources.append(KIRTIPUR)
    for key, name, base_url, path in _MINISTRY_CMS:
        sources.append(
            _cms_source(
                key,
                name,
                base_url,
                path,
                category="ministry",
            )
        )
    sources.extend([MOHA, MOLJPA])
    sources.extend(_INDIA_SCHOLARSHIPS)
    sources.extend(_CHINA_SCHOLARSHIPS)
    sources.extend(_GERMANY_SCHOLARSHIPS)
    sources.extend(_US_SCHOLARSHIPS)
    return {source.key: source for source in sources}


SOURCES: dict[str, SourceConfig] = _build_sources()


def get_source(key: str) -> SourceConfig:
    """Return a source by its short key, raising a helpful error if unknown."""

    try:
        return SOURCES[key]
    except KeyError as exc:
        available = ", ".join(sorted(SOURCES))
        raise KeyError(f"Unknown source {key!r}. Available sources: {available}") from exc


def list_sources() -> list[SourceConfig]:
    """Return all configured sources in registry order."""

    return list(SOURCES.values())
