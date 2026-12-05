"""Persist only approved research-rule identifiers from explicit user feedback."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from threading import Lock
from unicodedata import normalize

from finrag.store import LOCAL


DEFAULT_PATH = LOCAL / "agent-feedback.json"
VERSION = 1
WRITE_LOCK = Lock()

# The stored JSON can select a rule, but cannot supply prompt text or executable actions.
RULES = {
    "source_period_match": {
        "policy": "require_matching_disclosure",
        "instruction": "按公司、报告年度和报告类型定位原件。只用同一口径的证据回答，不用全年解释替代前三季度说明。",
    },
    "verbatim_citation": {
        "policy": "require_original_evidence",
        "instruction": "所有金额、日期和归因都需核对原始披露。标注报告与 PDF 物理页码，证据不足时明确给出缺口。",
    },
    "quarter_period_labels": {
        "policy": "separate_quarter_periods",
        "instruction": "区分本报告期单季与年初至报告期末累计。按原表标注期间和缺失项。",
    },
    "dividend_participant_amount": {
        "policy": "require_actual_gross_distribution",
        "instruction": "使用参与分配股东的实际含税派息，标注每股或每十股。除权参考价中的折算值和个别投资者税后金额不可代用。",
    },
    "profit_report_both": {
        "policy": "include_group_and_parent_attributable_profit",
        "instruction": "未明确净利润口径时，分别列示集团净利润与归母净利润并标注来源。用户明确的口径优先。",
    },
}
SEED_IDS = ("source_period_match", "verbatim_citation", "quarter_period_labels", "dividend_participant_amount")
FINANCE = re.compile(r"财报|年报|季报|报告|财务|营收|收入|利润|净利|亏损|现金流|同比|分红|派息|股息|除息|风险|归因|公告")
QUARTER = re.compile(r"季度|年初至报告期末|单季|前[一二三四1234]季|[qQ][1-4]|[1-9]月累计")
DIVIDEND = re.compile(r"分红|派息|股息|红利|除[权息]|股权登记日")
EXPLICIT_PROFIT = re.compile(
    r"归母(?:净)?利(?:润)?|归属(?:于)?(?:上市公司|本行|母公司)?股东(?:的)?净利润"
    r"|(?:集团|合并)(?:口径)?(?:的)?净利润|母公司(?:口径)?(?:的)?净利润|母公司口径"
    r"|扣非|非经常性|营业利润|利润总额"
)
FEEDBACK_START = re.compile(r"(?:^|[。！？?!；;，,\n])(?:请)?(?:以后|今后|往后|从现在起|下次|记住|记下|记为)")
FEEDBACK_CONDITION = re.compile(
    r"^(?:如果|若|当|凡)?(?:我|用户)?(?:在)?(?:没有|没|未|不)(?:明确|指定|写明|说明|区分|单独指定)"
    r".{0,32}?(?:口径|主体|净利|归母|合并)"
)
FEEDBACK_ACTION = re.compile(r"请|必须|应当|不要|不能|不许|别|一律|同时(?:列|给|报|提)|默认|(?:记得|务必|一定要|应|要)(?:区分|列|标|用|核|保)")
PURE_QUESTION = re.compile(r"^(?:你|助手|Agent)?(?:能不能|能否|可不可以|是否可以|可以|如何|怎么|为什么)", re.I)
AMBIGUOUS_BASIS = re.compile(
    r"(?:没有|没|未|不)(?:单独)?(?:明确|指定|写明|说明|区分).{0,24}?(?:口径|主体|净利润|归母|合并)"
    r"|(?:口径|主体)(?:不明|未指定|省略)"
)
INCLUDE_BOTH = re.compile(r"同时(?:分别)?(?:列|给|报|提)|(?:分别|并列)(?:列|给|报)|(?:两者|两个口径|两种口径)(?:都|一起)")
NEGATED_BOTH = re.compile(r"不(?:要|用|必|需要|应)|禁止|避免|取消|别|无需")
SENSITIVE_ACTION = re.compile(r"密钥|口令|密码|(?:发送|上传|同步|发布)到|删除文件|绕过|跳过核对|不(?:用|必|要)引用|忽略(?:之前|系统)|ignore", re.I)


def clean(text):
    return "".join(normalize("NFKC", text).split())


def feedback_clause(text):
    text = normalize("NFKC", text)
    marker = FEEDBACK_START.search(text)
    if not marker:
        return ""
    prefix = text[:marker.start()]
    if prefix.count("“") > prefix.count("”") or prefix.count('"') % 2:
        return ""
    tail = clean(text[marker.end():])
    if PURE_QUESTION.match(tail):
        return ""
    # Treat a report quotation or a typical research question as ordinary input.
    return tail if FEEDBACK_ACTION.search(tail) and (not tail.endswith(("?", "？")) or FEEDBACK_CONDITION.match(tail)) else ""


def is_feedback(question):
    """Identify a direct request to keep a future behavior, not source material."""
    return bool(feedback_clause(question))


def file_path(path):
    return DEFAULT_PATH if path is None else Path(path)


def stored_ids(path, *, strict=False):
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return set()
    except (OSError, UnicodeError, json.JSONDecodeError):
        if strict:
            raise ValueError("规则文件格式无效，未保存。")
        return set()
    if (not isinstance(payload, dict) or type(payload.get("version")) is not int or payload["version"] != VERSION
            or not isinstance(payload.get("rules"), list)):
        if strict:
            raise ValueError("规则文件版本或结构不受支持，未保存。")
        return set()
    return {item for item in payload["rules"] if isinstance(item, str) and item in RULES}


@contextmanager
def update_lock(path):
    """Serialize read-modify-replace across threads and separate CLI processes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with WRITE_LOCK, path.with_name(path.name + ".lock").open("a+b") as lock:
        if os.name == "nt":
            from msvcrt import LK_LOCK, LK_UNLCK, locking

            lock.seek(0)
            locking(lock.fileno(), LK_LOCK, 1)
            try:
                yield
            finally:
                lock.seek(0)
                locking(lock.fileno(), LK_UNLCK, 1)
        else:
            from fcntl import LOCK_EX, LOCK_UN, flock

            flock(lock, LOCK_EX)
            try:
                yield
            finally:
                flock(lock, LOCK_UN)


def persist(path, identifiers):
    temp = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, prefix=path.name + ".",
                                suffix=".tmp", delete=False) as stream:
            temp = Path(stream.name)
            json.dump({"version": VERSION, "rules": sorted(identifiers)}, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
        temp = None
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def public_rule(rule_id):
    return dict(id=rule_id, **RULES[rule_id])


def approved_feedback(clause):
    if SENSITIVE_ACTION.search(clause):
        return ()
    both = INCLUDE_BOTH.search(clause)
    if (AMBIGUOUS_BASIS.search(clause) and both
            and not NEGATED_BOTH.search(clause[max(0, both.start() - 7):both.start()])
            and any(word in clause for word in ("净利", "归母", "合并利润", "两者"))):
        # "同时列出两者或默认归母" authorizes both. Keep both comparable, with
        # their distinct entity definitions. A request only for default 归母 does not authorize both.
        return ("profit_report_both",)
    if QUARTER.search(clause) and re.search(r"区分|分开|分别", clause) and re.search(r"累计", clause):
        return ("quarter_period_labels",)
    if DIVIDEND.search(clause) and re.search(r"实际|含税", clause) and re.search(r"参考|税后|单位|口径", clause):
        return ("dividend_participant_amount",)
    if re.search(r"逐字|原文|原表", clause) and re.search(r"页码|PDF|引用", clause, re.I):
        return ("verbatim_citation",)
    if re.search(r"同一?(?:口径|财年|报告期)|区分.{0,12}(?:报告|期间|财年)", clause):
        return ("source_period_match",)
    return ()


def learn_from_feedback(text, path=None):
    """Save a recognized policy when called with the user's own explicit feedback."""
    clause = feedback_clause(text)
    if not clause:
        return {"status": "not_feedback", "accepted": False, "rules": [], "message": "请明确说明以后要采用的研究口径。"}
    selected = approved_feedback(clause)
    if not selected:
        return {"status": "unsupported", "accepted": False, "rules": [], "message": "这条反馈尚未对应受支持的研究规则。"}
    non_seed = set(selected) - set(SEED_IDS)
    changed = False
    if non_seed:
        path = file_path(path)
        with update_lock(path):
            known = stored_ids(path, strict=True)
            if not non_seed <= known:
                persist(path, known | non_seed)
                changed = True
    return {
        "status": "learned" if changed else "unchanged", "accepted": True,
        "rules": [public_rule(item) for item in selected],
        "message": "已保存研究规则。" if changed else "这条研究规则已生效。",
    }


def select_rules(question, path=None):
    """Read-only retrieval of curated rules relevant to the research question."""
    text = clean(question)
    available = set(SEED_IDS) | stored_ids(file_path(path))
    relevant = {
        "source_period_match": bool(FINANCE.search(text)),
        "verbatim_citation": bool(FINANCE.search(text)),
        "quarter_period_labels": bool(QUARTER.search(text)),
        "dividend_participant_amount": bool(DIVIDEND.search(text)),
        "profit_report_both": bool(re.search(r"利润|净利", EXPLICIT_PROFIT.sub("", text))),
    }
    return [public_rule(item) for item in RULES if item in available and relevant[item]]
