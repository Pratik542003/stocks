"""tracked universe and entity detection tables

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-30 21:44:44.409370
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
import app.database.types


revision: str = '0003'
down_revision: Union[str, None] = '0002'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # SQLite can retain the tables and first column if the original NOT NULL
    # additions failed on a populated universe. Resume that specific partial upgrade.
    connection = op.get_bind()
    existing = set()
    if connection.dialect.name == "sqlite" and not op.get_context().as_sql:
        inspector = sa.inspect(connection)
        existing = {c["name"] for c in inspector.get_columns("companies")}
        if "nse_industry" not in existing or not all(
            inspector.has_table(t) for t in ("article_company_mentions", "article_sector_tags")
        ):
            _create_entity_tables()
    else:
        _create_entity_tables()

    with op.batch_alter_table('companies', schema=None) as batch_op:
        if 'nse_industry' not in existing:
            batch_op.add_column(sa.Column('nse_industry', sa.String(length=80), nullable=True))
        for flag in ('in_nifty50', 'in_niftybank', 'in_sensex'):
            if flag not in existing:
                batch_op.add_column(sa.Column(flag, sa.Boolean(), server_default=sa.false(), nullable=False))

    with op.batch_alter_table('news_articles', schema=None) as batch_op:
        batch_op.add_column(sa.Column('entities_analyzed_at', app.database.types.UTCDateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column('entities_model_version_id', sa.Integer(), nullable=True))
        batch_op.create_index(batch_op.f('ix_news_articles_entities_model_version_id'), ['entities_model_version_id'], unique=False)
        batch_op.create_foreign_key(batch_op.f('fk_news_articles_entities_model_version_id_model_versions'), 'model_versions', ['entities_model_version_id'], ['id'], ondelete='SET NULL')


def _create_entity_tables() -> None:
    op.create_table('article_company_mentions',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('article_id', sa.Integer(), nullable=False),
    sa.Column('company_id', sa.Integer(), nullable=False),
    sa.Column('match_type', sa.Enum('name', 'ticker', 'brand', 'former_name', 'subsidiary', 'group', 'fuzzy_name', name='mentiontype', native_enum=False, length=19), nullable=False),
    sa.Column('matched_text', sa.String(length=200), nullable=False),
    sa.Column('confidence', sa.Float(), nullable=False),
    sa.Column('relevance_score', sa.Float(), nullable=False),
    sa.Column('mention_count', sa.Integer(), nullable=False),
    sa.Column('in_title', sa.Boolean(), nullable=False),
    sa.Column('evidence', sa.JSON(), nullable=False),
    sa.Column('model_version_id', sa.Integer(), nullable=True),
    sa.Column('created_at', app.database.types.UTCDateTime(timezone=True), nullable=False),
    sa.Column('updated_at', app.database.types.UTCDateTime(timezone=True), nullable=False),
    sa.CheckConstraint('confidence BETWEEN 0 AND 1', name=op.f('ck_article_company_mentions_confidence_range')),
    sa.CheckConstraint('relevance_score BETWEEN 0 AND 1', name=op.f('ck_article_company_mentions_relevance_range')),
    sa.ForeignKeyConstraint(['article_id'], ['news_articles.id'], name=op.f('fk_article_company_mentions_article_id_news_articles'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['company_id'], ['companies.id'], name=op.f('fk_article_company_mentions_company_id_companies'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['model_version_id'], ['model_versions.id'], name=op.f('fk_article_company_mentions_model_version_id_model_versions'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_article_company_mentions')),
    sa.UniqueConstraint('article_id', 'company_id', name=op.f('uq_article_company_mentions_article_id'))
    )
    with op.batch_alter_table('article_company_mentions', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_article_company_mentions_article_id'), ['article_id'], unique=False)
        batch_op.create_index('ix_article_company_mentions_company_relevance', ['company_id', 'relevance_score'], unique=False)

    op.create_table('article_sector_tags',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('article_id', sa.Integer(), nullable=False),
    sa.Column('sector_id', sa.Integer(), nullable=False),
    sa.Column('score', sa.Float(), nullable=False),
    sa.Column('sources', sa.JSON(), nullable=False),
    sa.Column('evidence', sa.JSON(), nullable=False),
    sa.Column('model_version_id', sa.Integer(), nullable=True),
    sa.Column('created_at', app.database.types.UTCDateTime(timezone=True), nullable=False),
    sa.Column('updated_at', app.database.types.UTCDateTime(timezone=True), nullable=False),
    sa.CheckConstraint('score BETWEEN 0 AND 1', name=op.f('ck_article_sector_tags_score_range')),
    sa.ForeignKeyConstraint(['article_id'], ['news_articles.id'], name=op.f('fk_article_sector_tags_article_id_news_articles'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['model_version_id'], ['model_versions.id'], name=op.f('fk_article_sector_tags_model_version_id_model_versions'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['sector_id'], ['sectors.id'], name=op.f('fk_article_sector_tags_sector_id_sectors'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_article_sector_tags')),
    sa.UniqueConstraint('article_id', 'sector_id', name=op.f('uq_article_sector_tags_article_id'))
    )
    with op.batch_alter_table('article_sector_tags', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_article_sector_tags_article_id'), ['article_id'], unique=False)
        batch_op.create_index('ix_article_sector_tags_sector_score', ['sector_id', 'score'], unique=False)


def downgrade() -> None:
    # ### commands auto generated by Alembic - please adjust! ###
    with op.batch_alter_table('news_articles', schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f('fk_news_articles_entities_model_version_id_model_versions'), type_='foreignkey')
        batch_op.drop_index(batch_op.f('ix_news_articles_entities_model_version_id'))
        batch_op.drop_column('entities_model_version_id')
        batch_op.drop_column('entities_analyzed_at')

    with op.batch_alter_table('companies', schema=None) as batch_op:
        batch_op.drop_column('in_sensex')
        batch_op.drop_column('in_niftybank')
        batch_op.drop_column('in_nifty50')
        batch_op.drop_column('nse_industry')

    with op.batch_alter_table('article_sector_tags', schema=None) as batch_op:
        batch_op.drop_index('ix_article_sector_tags_sector_score')
        batch_op.drop_index(batch_op.f('ix_article_sector_tags_article_id'))

    op.drop_table('article_sector_tags')
    with op.batch_alter_table('article_company_mentions', schema=None) as batch_op:
        batch_op.drop_index('ix_article_company_mentions_company_relevance')
        batch_op.drop_index(batch_op.f('ix_article_company_mentions_article_id'))

    op.drop_table('article_company_mentions')
    # ### end Alembic commands ###
