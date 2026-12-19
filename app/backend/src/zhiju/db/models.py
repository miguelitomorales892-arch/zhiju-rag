"""数据库 ORM：账号与公共知识库；导入模块不会连接数据库或创建表。"""

from datetime import date, datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    PrimaryKeyConstraint,
    String,
    Text,
    UniqueConstraint,
    false,
    func,
    text,
    true,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, query_expression


class Base(DeclarativeBase):
    """所有业务模型共用的元数据入口，供后续 Alembic 读取。"""


class User(Base):
    """知据应用账号；身份与停用规则由后端业务入口执行。"""

    __tablename__ = "users"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_users"),
        UniqueConstraint("username", name="uq_users_username"),
        CheckConstraint(
            "username ~ '^[a-z][a-z0-9_]{2,63}$'",
            name="ck_users_username_format",
        ),
        CheckConstraint(
            "length(btrim(password_hash)) > 0",
            name="ck_users_password_hash_not_blank",
        ),
    )

    # 传入函数而不是 uuid4()：每次 INSERT 分别生成 ID。
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    username: Mapped[str] = mapped_column(String(64, collation="C"))
    # 调用方必须先完成密码哈希；模型不会识别或自动转换明文密码。
    password_hash: Mapped[str] = mapped_column(Text)
    auto_memory_enabled: Mapped[bool] = mapped_column(server_default=true())
    is_admin: Mapped[bool] = mapped_column(server_default=false())
    is_active: Mapped[bool] = mapped_column(server_default=true())
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    # onupdate 由 SQLAlchemy 发出 UPDATE 时使用，不是数据库触发器。
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class KnowledgeBase(Base):
    """所有启用账号共享的知识库，created_by 仅记录创建来源。"""

    __tablename__ = "knowledge_bases"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_knowledge_bases"),
        CheckConstraint(
            "length(btrim(name)) > 0 AND name = btrim(name) "
            "AND name !~ '^[[:space:]]|[[:space:]]$'",
            name="ck_knowledge_bases_name_format",
        ),
        CheckConstraint(
            "status IN ('active', 'archived', 'deleting', 'delete_failed', 'deleted')",
            name="ck_knowledge_bases_status",
        ),
        # 归档、删除中和删除失败仍占用名称，只有清理完成才能复用。
        Index(
            "uq_knowledge_bases_name_not_deleted",
            "name",
            unique=True,
            postgresql_where=text("status != 'deleted'"),
        ),
        Index("ix_knowledge_bases_created_by", "created_by"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    # C 排序规则提供确定的大小写敏感比较，不受数据库默认排序规则影响。
    name: Mapped[str] = mapped_column(String(100, collation="C"))
    description: Mapped[str] = mapped_column(Text, server_default=text("''"))
    project_tag: Mapped[str | None] = mapped_column(String(100))
    default_product_version: Mapped[str | None] = mapped_column(String(100))
    # CHECK 约束合法取值；允许哪些状态转换由后续业务服务控制。
    status: Mapped[str] = mapped_column(String(20), server_default=text("'active'"))
    created_by: Mapped[UUID] = mapped_column(
        ForeignKey(
            "users.id", name="fk_knowledge_bases_created_by", ondelete="RESTRICT"
        )
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class AuthSession(Base):
    """只保存随机登录令牌的摘要；不包含明文令牌和角色缓存。"""

    __tablename__ = "auth_sessions"
    __table_args__ = (
        PrimaryKeyConstraint("token_hash", name="pk_auth_sessions"),
        Index("ix_auth_sessions_user_id", "user_id"),
        Index("ix_auth_sessions_expires_at", "expires_at"),
    )
    token_hash: Mapped[str] = mapped_column(String(64))
    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", name="fk_auth_sessions_user_id", ondelete="CASCADE")
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class LoginLimit(Base):
    """数据库共享的登录计数窗口，键是来源或用户名的摘要。"""

    __tablename__ = "login_limits"
    __table_args__ = (
        PrimaryKeyConstraint("key", name="pk_login_limits"),
        CheckConstraint("attempts > 0", name="ck_login_limits_attempts"),
        Index("ix_login_limits_resets_at", "resets_at"),
    )
    key: Mapped[str] = mapped_column(String(64))
    attempts: Mapped[int] = mapped_column(Integer)
    resets_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class DocumentUpload(Base):
    """不可变原件的申请与解析任务；parsed 尚不表示建立检索索引。"""

    __tablename__ = "document_uploads"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_document_uploads"),
        CheckConstraint(
            "status IN ('pending', 'rejected', 'queued', 'processing', 'needs_review', 'url_preview', 'parsed', 'failed', 'cancelled', 'deleted')",
            name="ck_document_uploads_status",
        ),
        CheckConstraint(
            "byte_size > 0 AND attempts >= 0", name="ck_document_uploads_sizes"
        ),
        Index(
            "uq_document_uploads_content",
            "knowledge_base_id",
            "content_hash",
            "processing_version",
            unique=True,
            postgresql_where=text("status NOT IN ('rejected', 'cancelled', 'deleted')"),
        ),
        Index("ix_document_uploads_dispatch", "status", "next_dispatch_at"),
        Index("ix_document_uploads_uploader", "uploaded_by"),
    )
    execution: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    # 仅新审批记录保存索引意图，历史解析结果不会被追溯发布。
    index_request: Mapped[dict[str, str | None] | None] = mapped_column(
        JSONB(none_as_null=True)
    )
    index_status: Mapped[str | None] = query_expression()

    @property
    def auto_index_pending(self) -> bool:
        """只向上传人暴露自动入库进度，不返回管理员选择的发布参数。"""
        return self.status == "parsed" and self.index_request is not None

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    knowledge_base_id: Mapped[UUID] = mapped_column(
        ForeignKey(
            "knowledge_bases.id",
            name="fk_document_uploads_knowledge_base",
            ondelete="RESTRICT",
        )
    )
    uploaded_by: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", name="fk_document_uploads_uploader", ondelete="RESTRICT")
    )
    reviewed_by: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", name="fk_document_uploads_reviewer", ondelete="RESTRICT")
    )
    source_url: Mapped[str | None] = mapped_column(String(2048))
    final_url: Mapped[str | None] = mapped_column(String(2048))
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source_version: Mapped[str | None] = mapped_column(String(100))
    source_title: Mapped[str | None] = mapped_column(String(255))
    processing_version: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    parse_mode: Mapped[str] = mapped_column(String(10), server_default=text("'auto'"))
    original_name: Mapped[str] = mapped_column(String(255))
    content_hash: Mapped[str] = mapped_column(String(64))
    byte_size: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), server_default=text("'pending'"))
    attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    error_code: Mapped[str | None] = mapped_column(String(64))
    # 正文可能很大；状态查询默认不取，预览在授权后显式加载。
    parsed_text: Mapped[str | None] = mapped_column(Text, deferred=True)
    parse_report: Mapped[dict[str, object] | None] = mapped_column(JSON)
    quality_reviewed_by: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", name="fk_upload_quality_reviewer", ondelete="RESTRICT")
    )
    quality_reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_token: Mapped[UUID | None] = mapped_column()
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_dispatch_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Document(Base):
    """逻辑文档的发布指针；仅在完整代次校验后原子切换。"""

    __tablename__ = "documents"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_documents"),
        CheckConstraint(
            "status IN ('active','deleting','delete_failed','deleted')",
            name="ck_documents_status",
        ),
        Index("ix_documents_knowledge_base", "knowledge_base_id"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    knowledge_base_id: Mapped[UUID] = mapped_column(
        ForeignKey(
            "knowledge_bases.id",
            name="fk_documents_knowledge_base",
            ondelete="RESTRICT",
        )
    )
    name: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(20), server_default=text("'active'"))
    # 不使用循环外键；发布事务检查代次归属，迁移/清理顺序保持单向。
    current_generation_id: Mapped[UUID | None] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class IndexGeneration(Base):
    """一次不可混用的切分/模型配置及可恢复任务。"""

    __tablename__ = "index_generations"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_index_generations"),
        CheckConstraint(
            "status IN ('queued','building','failed','cancelled','published','retired','deleting','delete_failed','deleted')",
            name="ck_index_generations_status",
        ),
        Index(
            "uq_index_generations_candidate",
            "document_id",
            unique=True,
            postgresql_where=text("status IN ('queued','building')"),
        ),
        Index("ix_index_generations_dispatch", "status", "next_dispatch_at"),
    )
    execution: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    document_id: Mapped[UUID] = mapped_column(
        ForeignKey(
            "documents.id", name="fk_index_generations_document", ondelete="RESTRICT"
        )
    )
    upload_id: Mapped[UUID] = mapped_column(
        ForeignKey(
            "document_uploads.id",
            name="fk_index_generations_upload",
            ondelete="RESTRICT",
        )
    )
    requested_by: Mapped[UUID] = mapped_column(
        ForeignKey(
            "users.id", name="fk_index_generations_requester", ondelete="RESTRICT"
        )
    )
    status: Mapped[str] = mapped_column(String(20), server_default=text("'queued'"))
    space_signature: Mapped[str] = mapped_column(String(64))
    dimensions: Mapped[int] = mapped_column(Integer)
    splitting_version: Mapped[str] = mapped_column(String(100))
    # 代次级元数据不可原地修改；旧数据保持未知，不能猜测为当前产品版本。
    product_version: Mapped[str | None] = mapped_column(String(100))
    document_type: Mapped[str | None] = mapped_column(String(20))
    lexical_version: Mapped[str | None] = mapped_column(String(100))
    chunk_size: Mapped[int] = mapped_column(Integer)
    chunk_overlap: Mapped[int] = mapped_column(Integer)
    chunk_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    lease_token: Mapped[UUID | None] = mapped_column()
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_dispatch_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    error_code: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class DocumentChunk(Base):
    """公开返回的片段真值；不读取 Qdrant payload 中的资料文本。"""

    __tablename__ = "document_chunks"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_document_chunks"),
        UniqueConstraint("generation_id", "ordinal", name="uq_document_chunks_ordinal"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True)
    generation_id: Mapped[UUID] = mapped_column(
        ForeignKey(
            "index_generations.id",
            name="fk_document_chunks_generation",
            ondelete="CASCADE",
        )
    )
    ordinal: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    start_offset: Mapped[int] = mapped_column(Integer)
    end_offset: Mapped[int] = mapped_column(Integer)
    start_line: Mapped[int] = mapped_column(Integer)
    end_line: Mapped[int] = mapped_column(Integer)
    title_path: Mapped[str] = mapped_column(Text)


class Conversation(Base):
    """账号私有会话；scope 保存最后一次实际提交的检索范围。"""

    __tablename__ = "conversations"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_conversations"),
        Index("ix_conversations_owner_updated", "owner_id", "updated_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", name="fk_conversations_owner", ondelete="CASCADE")
    )
    title: Mapped[str] = mapped_column(String(100))
    scope: Mapped[dict[str, object]] = mapped_column(JSONB)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class ConversationTurn(Base):
    """完整一轮的请求与响应；正在生成的占用可由后续请求回收。"""

    __tablename__ = "conversation_turns"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_conversation_turns"),
        Index("ix_turns_conversation_created", "conversation_id", "created_at"),
        Index(
            "uq_turns_running",
            "conversation_id",
            unique=True,
            postgresql_where=text("status = 'running'"),
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    conversation_id: Mapped[UUID] = mapped_column(
        ForeignKey("conversations.id", name="fk_turns_conversation", ondelete="CASCADE")
    )
    scope: Mapped[dict[str, object]] = mapped_column(JSONB)
    question: Mapped[str] = mapped_column(Text)
    retrieval_question: Mapped[str] = mapped_column(Text)
    target_context: Mapped[dict[str, object] | None] = mapped_column(
        JSONB, nullable=True
    )
    # 指代解释所依赖的历史来源身份，与本轮正文引用分开持久化。
    source_dependencies: Mapped[list[dict[str, object]]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(48))
    answer: Mapped[str] = mapped_column(Text)
    citations: Mapped[list[dict[str, object]]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PersonalMemory(Base):
    """只来自账号本人提交的记忆，编辑后视为显式保存。"""

    __tablename__ = "personal_memories"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_personal_memories"),
        UniqueConstraint("owner_id", "content", name="uq_memories_owner_content"),
        CheckConstraint("source IN ('explicit','auto')", name="ck_memories_source"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    owner_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", name="fk_memories_owner", ondelete="CASCADE")
    )
    content: Mapped[str] = mapped_column(String(240))
    source: Mapped[str] = mapped_column(String(16))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class DeepUsage(Base):
    """所有模型入口的每日预留量；沿用旧表名保留额度，不保存正文。"""

    __tablename__ = "deep_usage"
    __table_args__ = (PrimaryKeyConstraint("actor_id", "day", name="pk_deep_usage"),)

    actor_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", name="fk_deep_usage_actor", ondelete="CASCADE")
    )
    day: Mapped[date]
    reserved_tokens: Mapped[int]


class ModelConfigRevision(Base):
    """只存非敏感参数；最新ID为有效修订，回退通过追加实现。"""

    __tablename__ = "model_config_revisions"
    __table_args__ = (PrimaryKeyConstraint("id", name="pk_model_config_revisions"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    options: Mapped[dict[str, object]] = mapped_column(JSONB)
    created_by: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", name="fk_config_actor", ondelete="CASCADE")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class AdminAudit(Base):
    """管理变更与业务事务一并提交，保留操作者及目标标识，不级联删除。"""

    __tablename__ = "admin_audit"
    __table_args__ = (PrimaryKeyConstraint("id", name="pk_admin_audit"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    actor_id: Mapped[UUID]
    action: Mapped[str] = mapped_column(String(64))
    target_type: Mapped[str] = mapped_column(String(32))
    target_id: Mapped[str] = mapped_column(String(64))
    target_name: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class ExecutionTrace(Base):
    """问答元数据不含问题、回答或资料全文；会话轮次仅保存关联ID。"""

    __tablename__ = "execution_traces"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_execution_traces"),
        Index("ix_traces_owner_created", "owner_id", "created_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True)
    owner_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", name="fk_trace_owner", ondelete="CASCADE")
    )
    turn_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("conversation_turns.id", name="fk_trace_turn", ondelete="CASCADE")
    )
    details: Mapped[dict[str, object]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class AnswerFeedback(Base):
    """用户显式分享的意见；管理员不因此获得私人会话全文。"""

    __tablename__ = "answer_feedback"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_answer_feedback"),
        UniqueConstraint("trace_id", name="uq_feedback_trace"),
        CheckConstraint(
            "category IN ('missing','answer','citation','version','other')",
            name="ck_feedback_category",
        ),
        CheckConstraint(
            "status IN ('pending','reviewed','resolved')", name="ck_feedback_status"
        ),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    trace_id: Mapped[UUID] = mapped_column(
        ForeignKey("execution_traces.id", name="fk_feedback_trace", ondelete="CASCADE")
    )
    category: Mapped[str] = mapped_column(String(16))
    comment: Mapped[str] = mapped_column(String(1000))
    status: Mapped[str] = mapped_column(String(16), server_default=text("'pending'"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
