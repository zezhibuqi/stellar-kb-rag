"""关键词通道索引（ADR 0010）。

两件事：把切块文本写进 FTS5 索引（trigram 分词器，支持中文子串匹配），
以及按约定的取词规则做检索（MATCH 为主、LIKE 为降级、两条路都做领域过滤）。

注意：索引写入失败**不阻塞**灌库主流程，只在 documents.keyword_indexed_at 留痕。
"""

import logging
import math
import re

from config import Config
from models import get_connection, get_document
from splitter import split_markdown

logger = logging.getLogger("keyword_index")

# 取词：连续中文一段、连续英文数字一段（允许 - 与 .，便于型号如 SC-500）
_TERM_RE = re.compile(r"[\u4e00-\u9fff]+|[A-Za-z0-9][A-Za-z0-9._\-]*")
_MIN_MATCH_LEN = 3  # trigram 的固有限制：短于 3 字只能走 LIKE
_PHRASE_LEN = 6  # 中文片段不超过该长度时整段作短语词

_COLUMNS = (
    "doc_id",
    "chunk_id",
    "domain",
    "filename",
    "start_line",
    "parent_type",
    "parent_start_line",
    "parent_end_line",
)


def split_terms(query: str) -> list[str]:
    """按标点/空格/数字/英文把查询切成候选词。"""
    return [term for term in _TERM_RE.findall(query or "") if term]


def _fragments(term: str) -> list[str]:
    """长中文片段的补充词：头/中/尾各取 3~4 字，避免全量 trigram 造成召回噪声。"""
    size = 4 if len(term) >= 8 else 3
    middle = max(0, (len(term) - size) // 2)
    pieces = [term[:size], term[middle : middle + size], term[-size:]]
    return [piece for piece in dict.fromkeys(pieces) if len(piece) >= _MIN_MATCH_LEN]


def build_match_query(terms: list[str]) -> str:
    """拼 FTS5 MATCH 表达式：每个词包成字符串字面量、内部引号翻倍、用 OR 连接。"""
    quoted = []
    for term in terms:
        if len(term) < _MIN_MATCH_LEN:
            continue
        escaped = term.replace('"', '""')
        quoted.append(f'"{escaped}"')
    return " OR ".join(quoted)


def _escape_like(term: str) -> str:
    """转义 LIKE 通配符，保证用户/规划器给的字面量按原样匹配（防 `%` 全表通配）。"""
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _domain_clause(domains: list[str] | None, params: list) -> str:
    """拼领域过滤子句并把参数追加到 params；domains 为空表示不过滤（仅测试用）。"""
    if not domains:
        return ""
    placeholders = ", ".join("?" for _ in domains)
    params.extend(domains)
    return f" AND domain IN ({placeholders})"


def _rows(cursor) -> list[dict]:
    """把 FTS/LIKE 查询结果转成统一的行结构，两条路径共用同一字段名。"""
    return [
        {
            "doc_id": row["doc_id"],
            "chunk_id": row["chunk_id"],
            "domain": row["domain"],
            "filename": row["filename"],
            "start_line": row["start_line"],
            "parent_type": row["parent_type"],
            "parent_start_line": row["parent_start_line"],
            "parent_end_line": row["parent_end_line"],
            "content": row["content"],
        }
        for row in cursor.fetchall()
    ]


def _match_terms(
    conn, terms: list[str], domains, per_term: int
) -> list[tuple[str, list[dict]]]:
    """对每个词单独跑 FTS5 MATCH，返回 (词, 命中行) 列表；零命中的词不进池。

    每个词按 bm25 排序取前 per_term 条，配额在词之间平分，避免常见词吃满额度。
    """
    pools: list[tuple[str, list[dict]]] = []
    for term in terms:
        match_query = build_match_query([term])
        if not match_query:
            continue
        params: list = [match_query]
        where = _domain_clause(domains, params)
        rows = _rows(
            conn.execute(
                f"SELECT {', '.join(_COLUMNS)}, content FROM chunk_index "
                f"WHERE chunk_index MATCH ?{where} "
                f"ORDER BY bm25(chunk_index) LIMIT ?",
                params + [per_term],
            )
        )
        if rows:
            pools.append((term, rows))
    return pools


def _like_terms(
    conn, terms: list[str], domains, per_term: int
) -> list[tuple[str, list[dict]]]:
    """LIKE 兜底路径：短词（<3 字）与长片段派生的二字头/尾词走这里。

    自带独立配额、不参与 RRF——它只负责「把明显该命中的块捞进候选」。
    """
    pools: list[tuple[str, list[dict]]] = []
    for term in terms:
        params: list = [f"%{_escape_like(term)}%"]
        where = _domain_clause(domains, params)
        rows = _rows(
            conn.execute(
                f"SELECT {', '.join(_COLUMNS)}, content FROM chunk_index "
                f"WHERE content LIKE ? ESCAPE '\\'{where} LIMIT ?",
                params + [per_term],
            )
        )
        if rows:
            pools.append((term, rows))
    return pools


def _interleave(pools: list[tuple[str, list[dict]]], limit: int) -> list[dict]:
    """按词轮转取用：让每个词都有自己的配额，避免常见词淹没稀有词。"""
    merged: list[dict] = []
    seen: set = set()
    queues = [(term, list(rows)) for term, rows in pools]
    while len(merged) < limit and any(queues):
        progressed = False
        for term, queue in queues:
            while queue and len(merged) < limit:
                row = queue.pop(0)
                key = (row["doc_id"], row["start_line"])
                if key in seen:
                    continue
                seen.add(key)
                merged.append({**row, "matched_term": term})
                progressed = True
                break
        if not progressed:
            break
    return merged


def search(
    query: str, domains: list[str] | None = None, limit: int | None = None
) -> dict:
    """返回 {"rows": [...], "mode": "match"|"like"|"none"}。

    取词与执行规则（ADR 0010）：
    - 每个词**单独**查询并按词轮转取用。合成一条 OR 查询会让常见词（如年份）
      淹没有效词，把真正的目标块挤出配额。
    - 长于 3 字的中文片段额外产出 2 字头/尾词，只用于 LIKE 兜底——整段在语料里
      可能根本不存在（例：「年报释义」不存在，文档写的是「释义项」）。
    - MATCH 与 LIKE 是降级关系：短词直接 LIKE；MATCH 整条零命中时才走 LIKE。
      LIKE 使用独立配额，不占用关键词通道的召回额度。
    """
    limit = limit if limit is not None else Config.AGENT_KEYWORD_TOP_K
    terms = split_terms(query)
    if not terms:
        return {"rows": [], "mode": "none"}

    match_terms: list[str] = []
    like_terms: list[str] = []
    for term in terms:
        if len(term) >= _MIN_MATCH_LEN:
            match_terms.append(term)
            if len(term) > _MIN_MATCH_LEN and re.match(r"^[\u4e00-\u9fff]+$", term):
                like_terms.extend([term[:2], term[-2:]])
        else:
            like_terms.append(term)
    match_terms = list(dict.fromkeys(match_terms))
    like_terms = list(dict.fromkeys(like_terms))[:5]

    conn = get_connection()
    per_term = max(5, limit // max(1, len(match_terms)))
    match_pools = _match_terms(conn, match_terms, domains, per_term)
    # 降级按**词**判定而非按整条查询：短词、以及长片段派生的 2 字头/尾词，
    # 始终走 LIKE 兜底。否则「SC-300」命中就会掩盖「释义」无法字面匹配的事实。
    like_pools = _like_terms(conn, like_terms, domains, Config.AGENT_LIKE_TOP_K)
    pools = match_pools + like_pools
    if not pools:
        return {"rows": [], "mode": "none"}
    return {
        "rows": _interleave(pools, limit),
        "mode": "match" if match_pools else "like",
    }


def search_bm25_global(
    query: str, domains: list[str] | None = None, limit: int | None = None
) -> dict:
    """经典 BM25 实验基线：合成单条 OR 查询后按 FTS5 BM25 全局排序。

    本函数只用于 E1 对照，不参与生产检索。它与项目关键词通道的差异是：
    - 不对每个词单独配额，也不按词轮转；
    - 不做短词/长片段派生词的 LIKE 兜底。

    因此高频词可能淹没稀有词，三字以下查询在 trigram 索引上可能零命中；
    这些都是该基线本身的性质，不应为了结果好看而修正。
    """
    limit = limit if limit is not None else Config.AGENT_KEYWORD_TOP_K
    terms = list(dict.fromkeys(split_terms(query)))
    match_query = build_match_query(terms)
    if not match_query:
        return {"rows": [], "mode": "none"}

    params: list = [match_query]
    where = _domain_clause(domains, params)
    conn = get_connection()
    rows = _rows(
        conn.execute(
            f"SELECT {', '.join(_COLUMNS)}, content FROM chunk_index "
            f"WHERE chunk_index MATCH ?{where} "
            "ORDER BY bm25(chunk_index), rowid LIMIT ?",
            params + [limit],
        )
    )
    return {"rows": rows, "mode": "match" if rows else "none"}


def term_statistics(
    terms: list[str], domains: list[str] | None = None
) -> dict:
    """统计关键词在可访问语料中的文档频率与 IDF，供席位门槛使用。"""
    conn = get_connection()
    corpus_params: list = []
    corpus_where = ""
    if domains:
        placeholders = ", ".join("?" for _ in domains)
        corpus_where = f" WHERE domain IN ({placeholders})"
        corpus_params.extend(domains)
    corpus_chunks = int(
        conn.execute(
            f"SELECT COUNT(*) FROM chunk_index{corpus_where}", corpus_params
        ).fetchone()[0]
    )
    frequencies: dict[str, int] = {}
    for term in dict.fromkeys(terms):
        if not term:
            continue
        params: list = []
        where = _domain_clause(domains, params)
        if len(term) >= _MIN_MATCH_LEN:
            match_query = build_match_query([term])
            count = conn.execute(
                f"SELECT COUNT(*) FROM chunk_index "
                f"WHERE chunk_index MATCH ?{where}",
                [match_query] + params,
            ).fetchone()[0]
        else:
            like = f"%{_escape_like(term)}%"
            count = conn.execute(
                f"SELECT COUNT(*) FROM chunk_index "
                f"WHERE content LIKE ? ESCAPE '\\'{where}",
                [like] + params,
            ).fetchone()[0]
        frequencies[term] = int(count)
    return {
        "corpus_chunks": corpus_chunks,
        "document_frequency": frequencies,
        "idf": {
            term: math.log((corpus_chunks + 1) / (df + 1)) + 1
            for term, df in frequencies.items()
        },
    }


def index_document(doc_id: int) -> int:
    """重建单个文档的关键词索引（幂等：先按 doc_id 清干净）。"""
    doc = get_document(doc_id)
    if doc is None:
        return 0
    content = doc.get("source_content") or ""
    chunks = split_markdown(content)
    conn = get_connection()
    with conn:
        conn.execute("DELETE FROM chunk_index WHERE doc_id = ?", (doc_id,))
        conn.executemany(
            "INSERT INTO chunk_index (content, doc_id, chunk_id, domain, filename, "
            "start_line, parent_type, parent_start_line, parent_end_line) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    chunk["content"],
                    doc_id,
                    index,
                    doc["domain_name"],
                    doc["filename"],
                    chunk.get("start_line", 0),
                    chunk.get("parent_type", ""),
                    chunk.get("parent_start_line", 0),
                    chunk.get("parent_end_line", 0),
                )
                for index, chunk in enumerate(chunks)
            ],
        )
        conn.execute(
            "UPDATE documents SET keyword_indexed_at = CURRENT_TIMESTAMP WHERE id = ?",
            (doc_id,),
        )
    return len(chunks)


def delete_document(doc_id: int) -> None:
    """删除文档时按 doc_id 清理关键词索引（与 Chroma 清理成对调用）。"""
    conn = get_connection()
    with conn:
        conn.execute("DELETE FROM chunk_index WHERE doc_id = ?", (doc_id,))


def missing_document_ids() -> list[int]:
    """尚未写入关键词索引的文档 id（keyword_indexed_at IS NULL），回填与健康检查用。"""
    conn = get_connection()
    return [
        row["id"]
        for row in conn.execute(
            "SELECT id FROM documents WHERE keyword_indexed_at IS NULL ORDER BY id"
        ).fetchall()
    ]


def backfill() -> dict:
    """按缺失回填（幂等、可重复跑）。单个文档失败不影响其他文档。"""
    indexed = 0
    failed: list[int] = []
    for doc_id in missing_document_ids():
        try:
            index_document(doc_id)
            indexed += 1
        except Exception as exc:  # noqa: BLE001 - 回填失败不阻塞其余文档
            logger.warning("文档 %s 关键词索引失败：%s", doc_id, exc)
            failed.append(doc_id)
    return {"indexed": indexed, "failed": failed}
