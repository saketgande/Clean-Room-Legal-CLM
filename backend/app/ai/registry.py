from app.ai.schemas import (
    AssistantAnswerOutput,
    BrainAnswerOutput,
    ClauseExtractionOutput,
    ClauseLabelingOutput,
    ContractDocxGenerationOutput,
    ContractEditSuggestionsOutput,
    ContractMetadataOutput,
    ObligationExtractionOutput,
    PlaybookChatBuildOutput,
    PlaybookGenerationOutput,
    PlaybookRecommendationsOutput,
    PlaybookReviewOutput,
    PortfolioFilterOutput,
    PrivacyIncidentAssessmentOutput,
    RenewalExtractionOutput,
    SkillInfo,
    TabularCellOutput,
    TabularChatOutput,
    TabularRowOutput,
)
from app.ai.skill import SkillSpec


class SkillRegistry:
    def __init__(self) -> None:
        self._skills: dict[str, SkillSpec] = {}

    def register(self, spec: SkillSpec) -> None:
        if spec.name in self._skills:
            raise RuntimeError(f"Duplicate AI skill registered: {spec.name}")
        if not spec.prompt_key or not spec.prompt_version:
            raise RuntimeError(f"AI skill {spec.name} is missing prompt metadata")
        self._skills[spec.name] = spec

    def get(self, name: str) -> SkillSpec:
        try:
            return self._skills[name]
        except KeyError as exc:
            raise KeyError(f"Unknown AI skill: {name}") from exc

    def all(self) -> list[SkillSpec]:
        return sorted(self._skills.values(), key=lambda spec: spec.name)

    def public_info(self) -> list[SkillInfo]:
        return [
            SkillInfo(
                name=spec.name,
                version=spec.version,
                execution_mode=spec.execution_mode,
                prompt_key=spec.prompt_key,
                prompt_version=spec.prompt_version,
                output_schema_name=spec.output_schema_name,
                required_permission=spec.required_permission,
                feature_flag=spec.feature_flag,
                enabled_by_default=spec.enabled_by_default,
                requires_citations=spec.requires_citations,
                allows_mutation=spec.allows_mutation,
            )
            for spec in self.all()
        ]


skill_registry = SkillRegistry()

for registered_spec in [
    SkillSpec(
        name="contract_metadata_extraction",
        version="1.0.0",
        description="Extract supported contract metadata with citations.",
        execution_mode="job",
        prompt_key="contract_metadata_extraction",
        prompt_version="1.1.0",
        input_model=None,
        output_model=ContractMetadataOutput,
        required_permission="contract:read",
        resource_type="contract",
        requires_citations=True,
        allows_mutation=True,
        feature_flag="feature.ai.metadata_extraction",
        enabled_by_default=True,
        # Measured on the dev ledger: 11 of 112 runs (the long contracts) stopped at exactly 2048 and failed.
        # Successful answers use about 1,000 tokens (90th percentile 1,300), so this is room, not a charge.
        max_tokens=4096,
    ),
    SkillSpec(
        name="clause_extraction",
        version="1.0.0",
        description="Extract key clauses for Contract Brain and review.",
        execution_mode="job",
        prompt_key="clause_extraction",
        prompt_version="1.1.0",
        input_model=None,
        output_model=ClauseExtractionOutput,
        required_permission="contract:read",
        resource_type="contract",
        requires_citations=True,
        allows_mutation=True,
        feature_flag="feature.ai.clause_extraction",
        enabled_by_default=True,
        # Each clause comes back with its full text (it's what citations quote), so
        # a full-length contract needs more than 4096: the playbook-aligned
        # templates (2.4-4k words) were cut off there and stored no clauses.
        # settings.claude_max_tokens_ceiling caps this (boot refuses a lower one); a contract
        # that still doesn't fit fails the job visibly (the AI gateway rejects a cut-off answer).
        max_tokens=8000,
    ),
    SkillSpec(
        name="clause_labeling",
        version="1.0.0",
        description="Name the type of each clause the Documents reader segmented.",
        execution_mode="job",
        prompt_key="clause_labeling",
        prompt_version="1.1.0",
        input_model=None,
        output_model=ClauseLabelingOutput,
        required_permission="contract:read",
        resource_type="contract",
        # Text and offsets come from the segmentation, so there is nothing for
        # the model to quote — and nothing for a citation check to catch.
        requires_citations=False,
        allows_mutation=True,
        feature_flag="feature.ai.clause_extraction",
        enabled_by_default=True,
        # ~30 tokens a label; a 95-segment SaaS agreement overran 2048. The
        # cut-off guard fails the job visibly if even this isn't enough.
        max_tokens=6000,
        include_contract_text=False,
    ),
    SkillSpec(
        name="playbook_generation",
        version="1.0.0",
        description="Draft playbook rules (standard positions) from a source document.",
        execution_mode="job",
        prompt_key="playbook_generation",
        prompt_version="1.1.0",
        input_model=None,
        output_model=PlaybookGenerationOutput,
        required_permission="playbook:create",
        resource_type=None,
        requires_citations=False,
        allows_mutation=False,
        feature_flag="feature.ai.playbook_generation",
        enabled_by_default=True,
        max_tokens=8000,
    ),
    SkillSpec(
        name="playbook_chat_build",
        version="1.0.0",
        description="Conversationally build and refine a playbook draft from documents + chat.",
        execution_mode="job",
        prompt_key="playbook_chat_build",
        prompt_version="1.1.0",
        input_model=None,
        output_model=PlaybookChatBuildOutput,
        required_permission="playbook:create",
        resource_type=None,
        requires_citations=False,
        allows_mutation=False,
        feature_flag="feature.ai.playbook_chat_build",
        enabled_by_default=True,
        max_tokens=12000,
        user_text_key="message",
        answer_key="reply",
    ),
    SkillSpec(
        name="playbook_recommendations",
        version="1.0.0",
        description="Recommend playbook rule changes from real deviation/decision usage.",
        execution_mode="job",
        prompt_key="playbook_recommendations",
        prompt_version="1.1.0",
        input_model=None,
        output_model=PlaybookRecommendationsOutput,
        required_permission="playbook:create",
        resource_type=None,
        requires_citations=False,
        allows_mutation=False,
        feature_flag="feature.ai.playbook_recommendations",
        enabled_by_default=True,
        max_tokens=6000,
    ),
    SkillSpec(
        name="assistant_streaming",
        version="1.0.0",
        description="Assistant chat with contract handles, citations, and tools.",
        execution_mode="assistant",
        prompt_key="assistant_streaming",
        prompt_version="1.1.1",  # 1.1.0 (output models) + the tools rework (was 1.0.8 on its branch)
        input_model=None,
        output_model=AssistantAnswerOutput,
        required_permission="assistant:use",
        resource_type=None,
        requires_citations=False,
        allows_mutation=False,
        feature_flag="feature.ai.assistant_streaming",
        enabled_by_default=True,
        # Headroom for a full multi-issue memo without truncation (clamped by
        # claude_max_tokens_ceiling). A cut-off answer reads as "incomplete".
        max_tokens=8000,
        user_text_key="message",
    ),
    SkillSpec(
        name="contract_docx_generation",
        version="1.0.0",
        description="Create backend-renderable DOCX generation plans.",
        execution_mode="assistant_tool",
        prompt_key="contract_docx_generation",
        prompt_version="1.2.0",
        input_model=None,
        output_model=ContractDocxGenerationOutput,
        required_permission="contract:create",
        resource_type="contract",
        requires_citations=False,
        allows_mutation=True,
        feature_flag="feature.ai.docx_generation",
        enabled_by_default=True,
        max_tokens=16000,
        # The redraft brief already carries the current draft; appending the contract
        # context as well sent the whole contract twice.
        include_contract_text=False,
    ),
    SkillSpec(
        name="contract_edit_suggestions",
        version="1.0.0",
        description="Create tracked-change-ready contract edit suggestions.",
        execution_mode="assistant_tool",
        prompt_key="contract_edit_suggestions",
        prompt_version="1.1.0",
        input_model=None,
        output_model=ContractEditSuggestionsOutput,
        required_permission="contract:redline",
        resource_type="contract",
        requires_citations=True,
        allows_mutation=True,
        feature_flag="feature.ai.edit_suggestions",
        enabled_by_default=True,
        max_tokens=16000,
    ),
    SkillSpec(
        name="obligation_extraction",
        # 2.0.0: deadline wording as typed timing, no AI dates. The bump also stops
        # carry_forward_job replaying a 1.x date-shaped output into the new persist.
        version="2.0.0",
        description="Extract obligations with owners, deadline wording, recurrence, and citations.",
        execution_mode="job",
        prompt_key="obligation_extraction",
        prompt_version="2.1.0",
        input_model=None,
        output_model=ObligationExtractionOutput,
        required_permission="contract:read",
        resource_type="contract",
        requires_citations=True,
        allows_mutation=True,
        feature_flag="feature.ai.obligation_extraction",
        enabled_by_default=True,
        # Each obligation carries a typed timing block and a quote; 8000 cut off a 25k-character SaaS contract.
        max_tokens=16000,
    ),
    SkillSpec(
        name="renewal_extraction",
        # 2.0.0: term and notice wording as typed facts; code computes every date.
        version="2.0.0",
        description="Extract term, renewal and notice wording as typed facts with citations.",
        execution_mode="job",
        prompt_key="renewal_extraction",
        prompt_version="2.1.0",
        input_model=None,
        output_model=RenewalExtractionOutput,
        required_permission="contract:read",
        resource_type="contract",
        requires_citations=True,
        allows_mutation=True,
        feature_flag="feature.ai.renewal_extraction",
        enabled_by_default=True,
        # Every notice term carries its own quote.
        max_tokens=4096,
    ),
    SkillSpec(
        name="contract_brain_answer",
        version="1.0.0",
        description="Answer a Contract Brain question from retrieved, permission-filtered context with citations.",
        execution_mode="contract_brain",
        prompt_key="contract_brain_answer",
        prompt_version="1.1.0",
        input_model=None,
        output_model=BrainAnswerOutput,
        required_permission="assistant:use",
        resource_type="contract",
        requires_citations=True,
        allows_mutation=False,
        feature_flag="feature.ai.contract_brain",
        enabled_by_default=True,
        max_tokens=3072,
        # The answer is grounded only against the retrieved context. With the full
        # contract in the prompt too, a contract-scoped answer quoted text that
        # retrieval never returned, matched 0 citations and was suppressed whole.
        include_contract_text=False,
        user_text_key="question",
        answer_key="answer",
    ),
    SkillSpec(
        name="portfolio_filter",
        version="1.0.0",
        description="Turn a 'which / how many contracts' question into a typed filter that code runs over every accessible contract.",
        execution_mode="contract_brain",
        prompt_key="portfolio_filter",
        prompt_version="1.1.0",
        input_model=None,
        output_model=PortfolioFilterOutput,
        required_permission="assistant:use",
        resource_type=None,
        requires_citations=False,
        allows_mutation=False,
        feature_flag="feature.ai.contract_brain",
        enabled_by_default=True,
        max_tokens=1500,
        # The input is the question alone; no contract is read here.
        include_contract_text=False,
        user_text_key="question",
    ),
    SkillSpec(
        name="tabular_cell_extraction",
        # 1.1.0: a yes/no column also returns a typed verdict.
        version="1.1.0",
        description="Answer one tabular-review column question for one contract, with citations.",
        execution_mode="job",
        prompt_key="tabular_cell_extraction",
        prompt_version="1.2.0",
        input_model=None,
        output_model=TabularCellOutput,
        required_permission="assistant:use_ai_tools",
        resource_type="contract",
        requires_citations=True,
        allows_mutation=False,
        feature_flag="feature.ai.tabular_review",
        enabled_by_default=True,
        max_tokens=2048,
    ),
    SkillSpec(
        name="tabular_row_extraction",
        version="1.1.0",
        description="Answer all of one contract's tabular-review column questions in one call, with citations.",
        execution_mode="job",
        prompt_key="tabular_row_extraction",
        prompt_version="1.2.0",
        input_model=None,
        output_model=TabularRowOutput,
        required_permission="assistant:use_ai_tools",
        resource_type="contract",
        requires_citations=True,
        allows_mutation=False,
        feature_flag="feature.ai.tabular_review",
        enabled_by_default=True,
        max_tokens=8000,
    ),
    SkillSpec(
        name="tabular_review_chat",
        version="1.0.0",
        description="Answer questions over a completed tabular review using cell data and citations.",
        execution_mode="tabular_review",
        prompt_key="tabular_review_chat",
        prompt_version="1.1.0",
        input_model=None,
        output_model=TabularChatOutput,
        required_permission="assistant:use",
        resource_type=None,
        requires_citations=False,
        allows_mutation=False,
        feature_flag="feature.ai.tabular_review",
        enabled_by_default=True,
        max_tokens=2048,
        user_text_key="question",
        answer_key="answer",
    ),
    SkillSpec(
        name="playbook_review",
        version="1.0.0",
        description="Compare a contract against a governed playbook version and return cited deviations.",
        execution_mode="playbook_run",
        prompt_key="playbook_review",
        prompt_version="1.1.0",
        input_model=None,
        output_model=PlaybookReviewOutput,
        required_permission="playbook:run",
        resource_type="contract",
        requires_citations=True,
        allows_mutation=True,
        feature_flag="feature.ai.playbook_review",
        enabled_by_default=True,
        # Counterparty paper deviates on most rules, and each deviation carries its
        # quote and redline: a 4-page "their paper" NDA overran 4096 and stored no
        # review. settings.claude_max_tokens_ceiling caps this.
        max_tokens=8000,
    ),
    SkillSpec(
        name="privacy_incident_assessment",
        version="1.0.0",
        description="Assess a data-privacy incident's severity and notification obligations for the flow engine's privacy-assessment-agent step.",
        execution_mode="flow_task",
        prompt_key="privacy_incident_assessment",
        prompt_version="1.1.0",
        input_model=None,
        output_model=PrivacyIncidentAssessmentOutput,
        required_permission="intake:read",
        resource_type=None,
        requires_citations=False,
        allows_mutation=False,
        feature_flag="feature.ai.privacy_incident_assessment",
        enabled_by_default=True,
        max_tokens=1536,
    ),
]:
    skill_registry.register(registered_spec)
