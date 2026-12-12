"""Read, check and optionally redact a local table or structure."""
import argparse
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys
import unicodedata

sys.dont_write_bytecode = True


class UserError(Exception):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


class PrivacyError(UserError):
    def __init__(self):
        super().__init__("E_PRIVACY", "移除直接标识符或改用聚合表，再重新预检。日志不保存命中原文。")


SENSITIVE_KEYS = re.compile(
    r"案号|案件号|案件编号|身份证|证件号|统一社会信用代码|姓名|原告$|被告$|当事人$|"
    r"手机号|电话|联系方式|邮箱|住址|地址|出生日期|个人编码|裁判文书全文|事实原文|"
    r"^(?:(?:case|party|person|citizen)(?:number|no|id|name)|name|defendant|plaintiff|personalid|"
    r"email|phone|mobile|address|birthdate|idcard|nationalid|ssn|idnumber|"
    r"rawtext|judgmenttext)$", re.I
)
IDENTIFIERS = (
    re.compile(r"[(\[〔【](?:19|20)\d{2}[)\]〕】][^\n]{0,24}?[民刑行执赔知财破商诉保][^\n]{0,10}?\d{1,12}\s*号"),
    re.compile(r"(?<!\d)\d{6}[\s-]*(?:18|19|20)\d{2}[\s-]*\d{2}[\s-]*\d{2}[\s-]*\d{3}[\dXx](?![\dXx])"),
    re.compile(r"(?<!\d)(?:\+?86[ -]*)?1[3-9]\d[ -]*\d{4}[ -]*\d{4}(?!\d)"),
    re.compile(r"\b[\w.+-]+\x40[\w.-]+\.[A-Za-z]{2,}\b"),
    re.compile(r"/(?:Users|home)/|[A-Za-z]:[\\/]Users[\\/]", re.I),
)
MASK = "【已遮盖】"

# 匿名编码白名单：列名虽含“案号/编号”字样，但全部取值是纯自编匿名码
# （字母前缀+短数字，不含年份/法院/文书结构）时，视为已脱敏的研究编码，
# 不再触发 E_PRIVACY——法学实证的逐案编码表普遍如此。真实案号仍由
# IDENTIFIERS 的案号正则拦截。
CASE_CODE_KEY = re.compile(r"^(案件编号|案件号|案号|样本编号|案例编号)$")
ANON_CODE_VALUE = re.compile(r"^[A-Za-z]{1,4}[-_]?\d{2,6}$")


def normalize(value):
    return unicodedata.normalize("NFKC", str(value)).strip()


def sensitive_key(key):
    return bool(SENSITIVE_KEYS.search(re.sub(r"[\s_\-.]+", "", normalize(key))))


def sensitive_value(value):
    if value is None or isinstance(value, bool):
        return False
    return any(pattern.search(normalize(value)) for pattern in IDENTIFIERS)


def redact(value):
    if isinstance(value, dict):
        return {
            key: redact(item)
            for key, item in value.items()
            if not sensitive_key(key) and not sensitive_value(key)
        }
    if isinstance(value, list):
        return [redact(item) for item in value]
    return MASK if sensitive_value(value) else value


def pseudonym_columns(data):
    """收集“列名为案件编号类、且全部取值为匿名码”的键。"""
    values = {}
    def collect(value):
        if isinstance(value, dict):
            for key, item in value.items():
                norm = re.sub(r"[\s_\-.]+", "", normalize(key))
                if CASE_CODE_KEY.match(norm):
                    values.setdefault(norm, []).append(item)
                collect(item)
        elif isinstance(value, list):
            for item in value:
                collect(item)
    collect(data)
    safe = set()
    for key, vals in values.items():
        cleaned = [v for v in vals if v not in (None, "")]
        if cleaned and all(ANON_CODE_VALUE.match(normalize(str(v))) for v in cleaned):
            safe.add(key)
    return safe


def has_privacy(value, safe=None):
    if isinstance(value, dict):
        safe = safe if safe is not None else set()
        return any(
            (sensitive_key(key) and normalize(key) not in safe)
            or sensitive_value(key) or has_privacy(item, safe)
            for key, item in value.items()
        )
    if isinstance(value, list):
        return any(has_privacy(item, safe) for item in value)
    return sensitive_value(value)


def require_clean(value, safe=None):
    if has_privacy(value, safe):
        raise PrivacyError()


def with_pseudonyms(value):
    """计算匿名编码安全列，返回 (数据, 安全列集合)。"""
    return value, pseudonym_columns(value)


def local_path(raw):
    root = Path.cwd().resolve()
    path = Path(raw).resolve()
    if not path.is_relative_to(root):
        raise UserError("E_PATH", "数据、运行日志及成品路径须位于当前工作目录。")
    return path


def check_fields(fields):
    if not fields or "" in fields or len(set(fields)) != len(fields):
        raise UserError("E_FORMAT", "字段名须非空且唯一。")


def json_object(pairs):
    fields = [key for key, _ in pairs]
    if fields:
        check_fields(fields)
    return dict(pairs)


def read_data(raw):
    path = local_path(raw)
    if path.suffix.lower() not in {".csv", ".tsv", ".json"}:
        raise UserError("E_FORMAT", "输入须为 UTF-8 CSV、TSV 或 JSON。")
    try:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            if path.suffix.lower() == ".json":
                return path, None, json.load(stream, object_pairs_hook=json_object)
            delimiter = "\t" if path.suffix.lower() == ".tsv" else ","
            reader = csv.reader(stream, delimiter=delimiter, strict=True)
            headers = [value.strip() for value in next(reader, [])]
            check_fields(headers)
            rows = []
            for row in reader:
                if len(row) != len(headers):
                    raise UserError("E_FORMAT", "表格有行的字段数量与表头不符。")
                rows.append(dict(zip(headers, row)))
            return path, headers, rows
    except (OSError, UnicodeError, csv.Error, ValueError, RecursionError):
        raise UserError("E_INPUT", "无法读取输入，请检查路径、编码和文件结构。") from None


def audit(task, template, status, outputs=()):
    record = {
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "task": task,
        "template": template,
        "privacy_check": status,
        "outputs": list(outputs),
    }
    with local_path(".legal_figure_audit.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(record, ensure_ascii=False) + "\n")


def run_logged(task, template, action):
    status = {"privacy": "未执行", "template": template}

    def checked(data, actual_template=None):
        if actual_template is not None:
            status["template"] = actual_template
        status["privacy"] = "已阻断"
        data, safe = with_pseudonyms(data)
        require_clean(data, safe)
        status["privacy"] = "通过"

    outputs = []
    error = None
    try:
        outputs = action(checked)
    except UserError as exc:
        error = exc
    except (OSError, ValueError, RecursionError):
        error = UserError("E_LOCAL", "本地读写或数据处理失败，请检查格式、路径和权限。")
    try:
        audit(task, status["template"], status["privacy"], outputs)
    except (OSError, UserError):
        print("E_LOG  无法写入工作目录的审计日志。", file=sys.stderr)
        if error is None:
            return 2
    if error is not None:
        print(f"{error.code}  {error}", file=sys.stderr)
        return 3 if isinstance(error, PrivacyError) else 2
    print("OK", *outputs)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input")
    parser.add_argument("--mode", choices=("check", "mask"), default="check")
    parser.add_argument("--output", help="同格式的新文件，仅 mask 模式")
    args = parser.parse_args()

    def action(checked):
        local = local_path(args.input)
        if local.suffix.lower() in {".md", ".txt"}:
            if args.mode != "check":
                raise UserError("E_OPTION", "论文文本只支持预检，请先人工移除识别信息。")
            checked(local.read_text(encoding="utf-8-sig"))
            return []
        source, headers, data = read_data(args.input)
        header_values = dict.fromkeys(headers or ())
        if args.mode == "check":
            checked([header_values, data])
            return []
        if not args.output:
            raise UserError("E_OUTPUT", "mask 模式须指定新副本路径。")
        target = local_path(args.output)
        checked([target.relative_to(Path.cwd().resolve()).as_posix()])
        if source.suffix.lower() != target.suffix.lower() or target.exists():
            raise UserError("E_OUTPUT", "输出须为同格式、尚不存在的文件。")
        cleaned = redact(data)
        kept_headers = list(redact(header_values))
        checked([dict.fromkeys(kept_headers), cleaned])
        if headers and not kept_headers:
            raise UserError("E_FIELDS", "遮盖后没有可用字段，请先在本地重新聚合。")
        with target.open("x", encoding="utf-8", newline="") as stream:
            if headers:
                delimiter = "\t" if source.suffix.lower() == ".tsv" else ","
                writer = csv.DictWriter(stream, kept_headers, delimiter=delimiter)
                writer.writeheader()
                writer.writerows(cleaned)
            else:
                json.dump(cleaned, stream, ensure_ascii=False, indent=2, allow_nan=False)
                stream.write("\n")
        return [target.relative_to(Path.cwd().resolve()).as_posix()]

    return run_logged("privacy", args.mode, action)


if __name__ == "__main__":
    raise SystemExit(main())
