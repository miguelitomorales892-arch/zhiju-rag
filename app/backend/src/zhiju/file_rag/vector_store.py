"""仅封装向量读写，不读取业务权限或信任 payload 正文。"""

from collections.abc import Sequence
from dataclasses import dataclass
from importlib.metadata import version
from uuid import UUID

from qdrant_client import QdrantClient, models
from qdrant_client.common.version_check import is_compatible
from qdrant_client.http.exceptions import ResponseHandlingException, UnexpectedResponse

from zhiju.file_rag.lexical import LEXICAL_FIELD, LEXICAL_VERSION, lexical_text
from zhiju.settings import Settings


class VectorStoreError(Exception):
    """向量服务故障或空间配置不兼容，消息不包含服务响应。"""


@dataclass(frozen=True)
class VectorHit:
    """相似度越高越相关；不是答案可信概率。"""

    id: UUID
    score: float


def generation_filter(ids: Sequence[UUID]) -> models.Filter:
    """空白名单由调用方直接返回，绝不退化为无过滤查询。"""
    return models.Filter(
        must=[
            models.FieldCondition(
                key="generation_id",
                match=models.MatchAny(any=[str(value) for value in ids]),
            )
        ]
    )


class VectorStore:
    """调用方拥有 client；集合以模型空间签名隔离。"""

    def __init__(self, client: QdrantClient, collection: str, dimensions: int) -> None:
        self.client, self.collection, self.dimensions = client, collection, dimensions
        # 每次构建持有独立实例，多批写入只准备一次集合和词法索引。
        self._collection_ready = False
        self._lexical_ready = False

    def ensure_collection(self) -> None:
        """只在写入建立集合，读取缺失集合必须报告故障。"""
        try:
            if not self.client.collection_exists(self.collection):
                try:
                    self.client.create_collection(
                        self.collection,
                        vectors_config=models.VectorParams(
                            size=self.dimensions, distance=models.Distance.COSINE
                        ),
                    )
                except UnexpectedResponse as error:
                    # 多 worker 同时首次创建时只接受已存在冲突，然后重新核验。
                    if error.status_code != 409:
                        raise
            config = self.client.get_collection(self.collection).config.params.vectors
            if (
                not isinstance(config, models.VectorParams)
                or config.size != self.dimensions
                or config.distance != models.Distance.COSINE
            ):
                raise VectorStoreError("向量集合配置不兼容")
        except ResponseHandlingException, UnexpectedResponse, ValueError:
            raise VectorStoreError("向量服务暂不可用") from None

    def upsert(
        self,
        generation_id: UUID,
        ids: Sequence[UUID],
        vectors: Sequence[list[float]],
        *,
        texts: Sequence[str] | None = None,
    ) -> None:
        """确定性 ID 覆盖重试写入；wait 确保确认后才允许业务发布。"""
        if len(ids) != len(vectors) or any(len(v) != self.dimensions for v in vectors):
            raise VectorStoreError("向量维度或数量不符合配置")
        if texts is not None and len(texts) != len(ids):
            raise VectorStoreError("关键词文本与向量数量不一致")
        if not self._collection_ready:
            self.ensure_collection()
            self._collection_ready = True
        try:
            if texts is not None and not self._lexical_ready:
                self.client.create_payload_index(
                    self.collection,
                    LEXICAL_FIELD,
                    models.TextIndexParams(
                        type=models.TextIndexType.TEXT,
                        tokenizer=models.TokenizerType.WHITESPACE,
                        min_token_len=1,
                        max_token_len=8192,
                        lowercase=True,
                        scoring=True,
                    ),
                    wait=True,
                )
                self._lexical_ready = True
            self.client.upsert(
                self.collection,
                points=[
                    models.PointStruct(
                        id=str(key),
                        vector=value,
                        payload={"generation_id": str(generation_id)}
                        | (
                            {
                                LEXICAL_FIELD: lexical_text(texts[index]),
                                "lexical_version": LEXICAL_VERSION,
                            }
                            if texts is not None
                            else {}
                        ),
                    )
                    for index, (key, value) in enumerate(zip(ids, vectors, strict=True))
                ],
                wait=True,
            )
        except ResponseHandlingException, UnexpectedResponse, ValueError:
            raise VectorStoreError("向量写入失败") from None

    def keyword_count(self, generation_id: UUID) -> int:
        """只计同时写入词法版本的点；探测全文索引可查询后才允许发布。"""
        try:
            self.search_keywords("index_readiness_probe", [generation_id], 1)
            conditions: list[models.Condition] = [
                models.FieldCondition(
                    key="generation_id",
                    match=models.MatchValue(value=str(generation_id)),
                ),
                models.FieldCondition(
                    key="lexical_version",
                    match=models.MatchValue(value=LEXICAL_VERSION),
                ),
            ]
            return self.client.count(
                self.collection, count_filter=models.Filter(must=conditions), exact=True
            ).count
        except ResponseHandlingException, UnexpectedResponse, ValueError:
            raise VectorStoreError("关键词索引校验失败") from None

    def search_keywords(
        self, query: str, generations: Sequence[UUID], limit: int
    ) -> list[VectorHit]:
        """使用与入库相同的词项规则；不读payload正文、不放宽授权白名单。"""
        text = lexical_text(query)
        if not generations or not text:
            return []
        try:
            result = self.client.query_points(
                self.collection,
                query=models.TextQuery(text=text),
                using=LEXICAL_FIELD,
                query_filter=generation_filter(generations),
                limit=limit,
                with_payload=False,
            )
            return sorted(
                [
                    VectorHit(UUID(str(point.id)), point.score)
                    for point in result.points
                ],
                key=lambda hit: (-hit.score, hit.id.int),
            )
        except ResponseHandlingException, UnexpectedResponse, ValueError:
            raise VectorStoreError("关键词检索失败") from None

    def count(self, generation_id: UUID) -> int:
        """核对完整代次点数。"""
        try:
            return self.client.count(
                self.collection,
                count_filter=generation_filter([generation_id]),
                exact=True,
            ).count
        except ResponseHandlingException, UnexpectedResponse, ValueError:
            raise VectorStoreError("向量校验失败") from None

    def delete(self, generation_id: UUID) -> None:
        """删除可重入，集合尚未建立视为没有待清理点。"""
        try:
            if self.client.collection_exists(self.collection):
                self.client.delete(
                    self.collection,
                    points_selector=generation_filter([generation_id]),
                    wait=True,
                )
        except ResponseHandlingException, UnexpectedResponse, ValueError:
            raise VectorStoreError("向量清理失败") from None

    def search(
        self, vector: list[float], generations: Sequence[UUID], limit: int
    ) -> list[VectorHit]:
        """只查询调用方给出的已授权有效代次。"""
        if not generations:
            return []
        if len(vector) != self.dimensions:
            raise VectorStoreError("查询向量维度不符合配置")
        try:
            result = self.client.query_points(
                self.collection,
                query=vector,
                query_filter=generation_filter(generations),
                limit=limit,
                with_payload=False,
            )
            return sorted(
                [
                    VectorHit(UUID(str(point.id)), point.score)
                    for point in result.points
                ],
                key=lambda hit: (-hit.score, hit.id.int),
            )
        except ResponseHandlingException, UnexpectedResponse, ValueError:
            raise VectorStoreError("向量检索失败") from None


def create_vector_client(settings: Settings) -> QdrantClient:
    """每次操作拥有独立客户端，认证信息不写入集合名或日志。"""
    if not settings.qdrant_api_key.get_secret_value():
        raise VectorStoreError("向量服务必须配置认证密钥")
    client = QdrantClient(
        url=settings.qdrant_url,
        api_key=settings.qdrant_api_key.get_secret_value() or None,
        timeout=settings.qdrant_timeout_seconds,
        trust_env=False,
        # 上游后台探测另建 httpx 请求且读取系统代理，故改用本客户端同步验证。
        check_compatibility=False,
    )
    try:
        if not is_compatible(version("qdrant-client"), client.info().version):
            raise ValueError("incompatible version")
    except ResponseHandlingException, UnexpectedResponse, ValueError:
        client.close()
        raise VectorStoreError("向量服务版本不兼容或暂不可用") from None
    return client
