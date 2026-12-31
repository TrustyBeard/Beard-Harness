# Beard-Harness — Design & Direction

**Version 0.15 | Publication edition of the requirements baseline | 2026-12-31**

**Status:** Owner-approved direction with historical proposals and open decisions identified separately below. This publication edition changes only presentation and navigation; the v0.15 engineering obligations are unchanged. Version 0.15 incorporates seven owner-approved refinements concerning verification independence, evidence validity, instruction authority, completion integrity, empirical evaluation, architectural decision status and capability-aware execution. The first four are critical engineering obligations. Empirical evaluation and decision clarity are high-priority principles, and capability-aware execution is a supporting safeguard. Unrelated requirements remain unchanged. Version 0.14 incorporates the owner-approved verification-first engineering direction and resource-aware allocation of inference effort into v0.13; unrelated requirements remain unchanged. Version 0.13 incorporates four owner-approved engineering refinements concerning validation authority, failure containment, semantic invariants and verification precision into v0.12. Version 0.12 incorporates seven owner-approved architectural decisions on requirements compilation, relationship authority, resource-aware scheduling and recoverability into v0.11; unrelated requirements remain unchanged. This document revises v0.3 to incorporate the owner's subsequent clarifications, correct an out-of-scope historical collaboration proposal, and identify hardware-protection requirements. It retains the expanded product direction and the review of 24 historical development prompts. It describes the intended product, not verified current implementation. It does not authorize changes to the repository.

## How to use this document

- **Owner direction (O):** Derived from the owner's explicit decisions and the preceding Design & Direction document. These are the proposed baseline requirements to preserve unless the owner revises them.
- **Historical synthesis (H):** Capabilities or principles reconstructed from earlier AI-generated development prompts, including associated proposed safeguards. They are proposed for confirmation, not automatically approved requirements. An explicit owner clarification supersedes historical prompt evidence.
- **Open decision (?):** A question requiring owner judgment or evidence from the implementation. It is not an instruction to build a new subsystem.

Where a section combines these sources, its historical additions are identified separately. The labels establish the origin and authority of requirements; they are not a measure of implementation maturity. Within historical sections, “shall” expresses a proposed requirement if ratified.

**Requirement and decision status (O)**

Record the authority of a statement separately from its role and supporting evidence. Distinguish enduring product or engineering requirements, approved architectural decisions about how to satisfy them, and hypotheses about whether a proposed mechanism will produce its intended benefit. An approved architectural decision may still depend on an empirically unverified hypothesis. Preserve the approved decisions in this document while making their assumptions and validation needs visible. Approval establishes authority to use a direction within its authorized scope. Evidence establishes whether it works. Review and revise architectural decisions when evidence warrants doing so, with appropriate owner adjudication. A disproven implementation hypothesis does not by itself remove the underlying requirement.

The owner retains final authority over product intent. Historical prompts are evidence of previous work and proposed solutions, not binding architectural specifications. Existing code establishes what the software does, not what it ought to do. Keep this document separate from operational model instructions until its role is explicitly authorized.

## Reading guide

| Part | Sections | Focus |
| --- | --- | --- |
| I | 1–3 | Product identity and non-negotiable engineering obligations |
| II | 4–8 | User experience, autonomy, profiles, requirements and lifecycle |
| III | 9–15 | Models, execution, collaboration, external tools and creative production |
| IV | 16–20 | Verification, accessibility, security, permissions and delivery |
| V | 21–25 | Continuity, import, change preservation, knowledge and recovery |
| VI | 26–30 | Acceptance scenarios, architecture review, open decisions and change control |

For an initial reading, concentrate on the O sections and the H proposals requiring confirmation. Use Part VI to guide source-code investigation. See the [Implementation Assessment](IMPLEMENTATION_ASSESSMENT.md), [Development Roadmap](DEVELOPMENT_ROADMAP.md), and [Development Process](DEVELOPMENT_PROCESS.md) for the evidence, current work and workflow.

---

# Part I — Product identity and foundational requirements

## 1. Mission and definition of success (O)

Enable individuals without programming or software engineering experience to create, maintain, and modify functional, secure, reliable, accessible, and usable software through natural-language conversation.

Beard-Harness assumes responsibility for the engineering work needed to transform a user's product idea into a working application. It is a persistent software engineering and maintenance environment, not merely an interactive coding assistant or a one-time code generator.

**Definition of success:** A user can express what a product should accomplish in ordinary language and receive usable software that fulfills the stated intentions, includes appropriate implied functionality, and has been meaningfully verified for its intended environment without requiring the user to become a software engineer. Limitations and unresolved risks are communicated honestly.

Technical expertise is optional, not irrelevant. Experienced developers, artists, designers, and other professionals can participate directly and use tools and workflows they already understand.

### Inclusivity and accessibility to creation (O)

**Accessibility to the process of creation itself.**

Beard-Harness exists to democratize technical creation by enabling individuals to realize their ideas regardless of their programming expertise, available time or preferred creative discipline. It shall adapt to the user's capabilities and circumstances while assuming responsibility for the engineering rigor necessary to produce reliable, secure and usable outcomes. The user retains ownership of the vision, creative direction and consequential decisions.

Inclusivity by design extends accessibility to participation in creation itself. Artists, caregivers, storytellers and other creators should be able to realize their visions without being required to acquire an unrelated technical discipline or sustain uninterrupted development sessions. Support familiar creative workflows, flexible participation, delegation and resumable collaboration, subject to available capabilities and resources. This broader principle complements, rather than replaces, the concrete accessibility obligations in §17.

Evaluate consequential design decisions by asking whether they reduce barriers to creation or transfer unnecessary burdens back to the user. This principle guides existing requirements and does not independently authorize new implementation scope.

### Economic accessibility (O)

Beard-Harness shall seek to minimize the financial and computational barriers to technical creation. It shall favor efficient architecture, affordable consumer hardware, local inference and freely available tools where practical. Access to paid services or high-end hardware shall expand available capabilities rather than constitute an unnecessary prerequisite for participation. Resource efficiency shall not come at the expense of essential security, reliability or engineering rigor.

## 2. Intended users, use cases, and user experience (O)

The normal entry point is a conversational interface, initially using local inference, in which a user describes their intended software, goals, constraints, assets, and preferences. Beard-Harness translates that conversation into an appropriate engineering plan and carries out authorized work.

Users shall be able to:

- Create new software, from simple static websites and utilities to more complex applications and games.
- Import software Beard-Harness did not create and establish the context necessary to maintain it.
- Upload externally prepared tickets, collections of tickets, roadmaps, or complete product or technical specifications and develop from the authorized material.
- Resume and maintain projects over the long term, including after changing models or restarting the program.
- Delegate engineering and routine product choices, or participate directly in decisions and implementation.
- Use their own assets, familiar professional applications, and existing development workflows.
- Receive software in a form appropriate to its intended use, subject to available platform and deployment capabilities.

Advanced controls shall remain available without being prerequisites for ordinary use. A user should not be required to know which language, framework, testing library, dependency manager, or architectural pattern to select.

## 3. Foundational engineering obligations (O)

The following obligations are part of delivering professionally engineered software. They do not disappear because the user did not know to request them or delegated decisions to Beard-Harness.

| Principle | Intended behavior |
| --- | --- |
| Intent preservation | Explicit user requirements remain authoritative throughout the lifecycle. |
| Requirements discovery | Infer essential functionality, appropriate conventions, and technical requirements that the user may not know to request. |
| Adaptive autonomy | Adjust the user's involvement to their preferences and the consequences of decisions. |
| Proportional engineering | Match architecture, implementation complexity, testing, and hardening to the project and its risks. |
| Single Responsibility Principle | Maintain cohesive component responsibilities, explicit boundaries and one principal reason to change. |
| Responsibility boundary verification | Verify that component handoffs preserve intended behavior, not merely that isolated components work. |
| Verification-first engineering | Prioritize evidence that intended outcomes are correct over the volume or speed of generated implementation; use deterministic enforcement to preserve scarce reasoning resources. |
| Verification independence | Protect acceptance criteria and verification evidence from unauthorized changes by the implementation process. |
| Verification evidence validity | Track applicability of verification evidence and reverify affected outcomes when relevant conditions change. |
| Instruction authority | Treat acquired information according to its provenance, scope and authorized role. Enforce permissions outside model interpretation where practical. |
| Completion integrity | Derive completion claims from the applicable verified and reconciled milestones. |
| Empirical engineering effectiveness | Evaluate significant architectural mechanisms against their intended benefits and costs. |
| Verification validity | Design tests capable of detecting incorrect or absent intended behavior; limit claims to the actual verification boundary. |
| Enforcement over instruction | Prefer proportionate deterministic controls over exclusive reliance on model compliance. |
| Closed-loop policy enforcement | Detect or prevent deviations, verify outcomes and adapt corrective context without changing rule authority. |
| Developer comprehensibility | Favor understandable, discoverable and maintainable code in Beard-Harness and generated software. |
| Solution parsimony | Prefer the most direct adequate solution; avoid unnecessary complexity, dependencies, token consumption, and speculative features without sacrificing necessary engineering rigor. |
| Functional completeness | Features work across relevant application layers, not just at the interface. |
| Security and privacy | Protect users, data, and the host; avoid unnecessary collection or exposure. |
| Reliability and resource management | Handle failures, state changes, concurrency, and resource lifecycles appropriately; protect consumer hardware during sustained operation. |
| Accessibility and inclusive design | Incorporate appropriate accessibility support by default. |
| Usability and experience | Validate actual workflows, interaction, and visual or experiential quality. |
| Maintainability and change preservation | Enable future work while protecting unrelated functionality and established design decisions. |
| Local-first operation | Operate locally by default; external capabilities are optional and authorized. |
| Knowledge continuity and isolation | Preserve understanding without allowing unrelated contexts to contaminate one another. |
| Interoperability and human agency | Support existing professional tools and meaningful human participation. |
| Evidence and transparency | Report what was done, what was verified, and what remains uncertain. |

A simple project warrants simpler engineering, not superficial engineering. A complex or high-risk project warrants more extensive verification, not unnecessary complexity for its own sake.

**Single Responsibility Principle (O):** Software components shall maintain clearly defined, cohesive responsibilities and explicit boundaries. Each component shall have one principal reason to change. Distinct responsibilities shall be separated when they have independent change drivers, ownership, lifecycle or verification requirements. Orchestration components may coordinate multiple responsibilities without absorbing their underlying implementation.

This principle shall apply to Beard-Harness itself and the software it produces, proportionate to project complexity. Compliance shall be evaluated during architectural planning, implementation, refactoring and engineering review. Define component ownership and prohibited responsibilities, enforce dependency and ticket-scope boundaries, and use architectural tests where boundaries can be checked mechanically. Engineering review shall assess semantic cohesion and independent reasons for change where automated checks are insufficient. Separate responsibilities, not necessarily files; avoid unnecessary abstractions, services or dependencies in accordance with solution parsimony. Module size alone does not establish a violation.

**Centralized knowledge and distributed enforcement (O):** Maintain a single authoritative implementation of shared domain rules where practical. Components consuming those rules shall enforce applicable prerequisites at their responsibility boundaries by invoking the authoritative implementation and responding appropriately to its results, rather than duplicating its logic. This does not remove component-specific interpretation or validation of distinct domain responsibilities. See §27.

**Responsibility boundary verification (O):** Test responsibility boundaries, not merely individual responsibilities.

Beard-Harness and the software it produces shall verify that information, state, instructions, and execution results are correctly transferred, received, interpreted, and acted upon across component boundaries.

Successful isolated component tests shall not be treated as sufficient evidence of successful integration. Verification shall address relevant interfaces, process boundaries, failure propagation, and observable downstream behavior through proportionate integration and end-to-end testing.

This obligation shall apply during initial development, maintenance, integration, and architectural refactoring. See §16.

**Verification validity (O):** Beard-Harness and the software it produces shall design and review tests for their ability to distinguish intended behavior from plausible incorrect behavior. A passing test shall not establish more than the behavior actually exercised and asserted. Test doubles shall not be treated as evidence of the real components they replace. Apply contrasting inputs, meaningful negative cases and representative integration evidence where appropriate to reduce false positives. See §16.

**Independent verification and evidence integrity (O):** The implementation process shall be unable to unilaterally redefine its own acceptance criteria, remove applicable verification obligations or misrepresent evidence. Legitimate corrections to tests and requirements shall remain possible under the applicable authority, with recorded justification and preservation of traceability. Verification evidence shall remain associated with the conditions under which it was collected. See §16.

**Completion integrity (O):** Determine completion from reconciliation of applicable requirements, execution outcomes, verification evidence and durable state. A model's report of success or a persisted status flag alone shall not establish completion. Report intermediate milestones, failed prerequisites, unresolved evidence and recovery needs accurately. See §§16 and 25.

**Enforcement over instruction (O):** Where engineering obligations, permissions, constraints and lifecycle requirements can reasonably be enforced through deterministic software mechanisms, Beard-Harness shall favor such enforcement over exclusive reliance on model instructions. Model reasoning shall complement enforceable controls and support judgment where mechanical verification is insufficient. Enforcement shall respect user authority and authorized delegation. See §27.

**Verification-first engineering (O):** Engineering effort shall prioritize establishing the correctness of outcomes over the production of implementation artifacts. Deterministic enforcement shall reduce preventable errors and unnecessary reasoning expenditure, preserving computational resources for implementation and verification tasks that genuinely require inference. The model shall not be required to repeatedly reason about rules, state transitions or other obligations that authoritative software mechanisms can reliably resolve or enforce.

Compliance with engineering rules is necessary but does not by itself establish that software fulfills user intent. Once mechanically enforceable obligations are satisfied, verification of functional correctness, integration, semantic alignment and actual user experience remains essential. Apply deterministic checks wherever reliable; use model judgment or human adjudication for questions that cannot be resolved mechanically. Neither model confidence nor a passing structural check substitutes for evidence of correct outcomes. This obligation applies equally to Beard-Harness and the software it produces (§16).

**Closed-loop policy enforcement and adaptive corrective context (O):** Evaluate attempted actions and observable outcomes against applicable authoritative rules. Prevent unauthorized or consequential irreversible actions before execution where feasible; detect, reject or contain other violations and verify corrective outcomes. Adapt the presentation and emphasis of model instructions in response to evidenced deviations without weakening applicable constraints or changing their authority. See §§16 and 27.

**Developer comprehensibility (O):** Beard-Harness and the software it produces shall favor clear, cohesive and discoverable implementations that enable developers unfamiliar with the codebase to understand, maintain, diagnose and extend it. Naming, organization, dependency boundaries, control flow and documentation shall support comprehension without introducing unnecessary abstraction or complexity.

**Solution parsimony (O):** Follow the most direct solution that meets the actual requirements, including security, accessibility, reliability, maintainability, and verification. Avoid overengineered abstractions, redundant prompts and explanations, gratuitous dependencies, speculative features, and unnecessarily broad edits. A Ponytail-style instruction set is a candidate way to reinforce this behavior, not a required third-party dependency or a mandate to reproduce that tool. The principle is to minimize unnecessary complexity, not functionality or rigor.

**Historical synthesis (H):** Resource awareness, reversibility, responsible distribution, and verified workflow transitions should be treated as additional cross-cutting obligations. Their proposed behavior is developed below.

---

# Part II — Interaction, requirements, and technical design

## 4. First-run operation and ongoing usability (O)

Beard-Harness shall provide a functional first-run experience without requiring the user to manually construct configuration files or understand internal settings. Where initialization can be performed automatically, the system shall assume responsibility for it.

Operational failures must be visible and accurately described. A silent substitution that conceals a failed operation or changes the intended functionality is not an acceptable fulfillment of “just works.” Documented defaults, deliberate initialization, and transparent recovery are distinct from concealed failure.

When hardware, credentials, toolchains, permissions, or other genuinely required resources are unavailable, the system shall explain the limitation and offer appropriate next steps instead of pretending to have completed work.

**Capability-aware operation (proposed safeguard):** Distinguish what Beard-Harness is designed to support from what is available on the current host. Detect relevant model, memory, thermal-monitoring, operating-system, toolchain, integration, verification, and connectivity capabilities where feasible; use this information to plan and report limitations. An unavailable capability must not be presented as an implemented or verified outcome. A safe, disclosed alternative may be offered, but it must not silently alter the intended result or bypass user constraints.

### Proposed experience refinements (H)

- Detect supported local inference engines and make selection or initialization straightforward without editing JSON.
- Offer optional learning experiences, such as a sample project, without requiring them before productive use.
- Provide understandable build summaries, previews, and actionable recovery guidance.
- Offer concise, contextual assistance when a user asks how to operate the interface. Visual pointers should be nonblocking, dismissible, and disableable persistently, rather than unsolicited or repetitive.
- Make Beard-Harness's own interface accessible and appropriate to the user's device and interaction needs. Preserve access to more detailed technical information for those who want it.

Specific screens, control names, localization scope, and sample-build timing targets remain implementation or product decisions, not commitments established by this section.

## 5. Adaptive autonomy and user authority (O)

Beard-Harness shall adapt its level of user interaction to project complexity, risk, ambiguity, and the user's desired involvement.

- Resolve routine technical and delegated product decisions internally when reasonable choices exist.
- Infer appropriate features without requiring users to enumerate conventional functionality.
- Ask concise clarifying questions when unresolved choices materially affect the product's intended experience, privacy, risk, cost, scope, or require additional authorization.
- Respect a user's expressed preference to delegate decisions. When meaningful unresolved choices are negligible, proceed autonomously rather than prolonging discovery.
- Support collaborative planning when the user wants it or consequential uncertainty warrants it.
- Allow the user to change their level of involvement throughout the lifecycle.
- Preserve consequential assumptions, inferred requirements, and decisions for subsequent review.

Delegation does not authorize disregarding explicit requirements, reducing engineering quality, or undertaking unrelated or unauthorized external actions. In particular, **the amount of human involvement and the rigor of the engineering are independent.**

### User authority and configurability (O)

Beard-Harness shall provide sensible, protective and accessible defaults without unnecessarily restricting user control. Users shall retain authority over configurable application policies, including the ability to modify or disable protective mechanisms. Consequential overrides shall communicate relevant risks proportionately without imposing unnecessary friction. Autonomous components shall respect the authority explicitly delegated to them. Configuration scopes shall establish applicability, persistence and resolution precedence rather than supersede legitimate user authority. External hardware, operating-system and third-party permission constraints remain applicable.

### Execution authorization (H)

Planning, approving a build, executing a build, and undertaking an external or irreversible action are distinct states. An explicit conversational go-ahead or appropriate interface action may authorize development of the agreed scope. The system should recognize genuine authorization in context, rather than merely matching words found in negations, questions, or quoted text. No extra routine approval should be required after valid authorization.

The conversational assistant shall distinguish work it has planned, handed off, begun, completed, and verified. A generated specification is not evidence that files were modified or tests passed.

## 6. Persistent user profiles and adaptive communication (O)

Beard-Harness shall maintain a persistent, user-specific profile to support personalized interaction and collaborative development.

The profile may include technical experience, relevant domain expertise, preferred tools, communication and pacing preferences, desired participation, and established development preferences. Technical proficiency shall be treated as contextual, multidimensional, and capable of evolving.

Questions, explanations, terminology, and presentations of engineering decisions shall be tailored to the user's relevant knowledge and preferences. A novice may want to learn through participation; an expert may want routine work completed independently. Proficiency does not determine desired involvement.

Profile information shall remain local by default, be inspectable and correctable by the user, and not be transmitted externally without appropriate authorization. Inferred preferences shall not override explicit project requirements or become mandatory for unrelated projects.

### Opt-in memory and local privacy (O)

Separate communication adaptation (what helps a person understand) from recurring product preferences (what they commonly prefer to build). When requesting permission to preserve a preference or other user-specific information, explicitly inform the user that persisted information stays local and private on their system and is not transmitted off the system as part of remembering it. Persist only information that the user authorizes for this purpose, allow inspection, correction and removal, and apply local privacy protections.

Permission to preserve information is not permission to send it to an external service. Neither enabling a frontier model nor enabling shared project synchronization shall automatically include saved profiles or preferences in external requests or repository contents. If a separate, exceptional disclosure is requested, explain what would leave the system and obtain specific authorization before doing so.

### Proposed profile refinements (H)

Consider separate selectable profiles for different people sharing an installation. Learn only what is appropriate to the user's choices.

A profile should not impose a fixed proficiency level across every domain or require a lengthy onboarding questionnaire.

## 7. Requirements engineering, traceability, and technical selection (O)

Beard-Harness shall distinguish:

- Explicit user requirements and prohibitions.
- Essential or reasonably inferred functionality.
- Delegated product preferences.
- Engineering decisions and default engineering obligations.
- Assumptions and unresolved questions.

Inferred features shall not override explicit requirements or undermine the intended experience. A feature being common does not alone establish that it is appropriate.

Maintain traceability from requirements through implementation decisions and verification evidence. Requirements that have not been meaningfully verified must remain distinguishable from verified ones. A model's own assumption shall not be retrospectively represented as a user instruction.

### Preservation of parent requirements (O; decision 001)

Original requirements remain authoritative throughout decomposition, implementation, verification and maintenance. Derived requirements are obligations necessary to satisfy their parents, not replacements for them. Preserve stable requirement identity, source intent, ancestry, applicable inherited constraints and acceptance criteria. Changes to authoritative intent require appropriate authorization. Completion of all children makes a parent eligible for independent outcome verification; it does not establish parent satisfaction. Revalidate affected requirements after consequential changes (§16).

### Explicit requirements relationships (O; decision 002)

Maintain a traversable requirements graph preserving hierarchical ancestry and explicit cross-cutting relationships. Represent derivation, dependencies, constraints, conflicts and links to implementation and verification evidence. Connect requirements to relevant repository structures, including AST and dependency mappings where available. Distinguish what must be true and why from where and how it is implemented. Externalize established relationships so smaller models can decompose and reassemble requirements without repeatedly inferring them. This is a logical representation, not a requirement for a graph database.

### Evidence-based relationship authority (O; decision 003)

Distinguish observed facts, deterministic derivations, semantic hypotheses and authorized decisions. Preserve origin, evidence, validation state and authority for relationships. Automatically establish mechanically observable or reliably derivable relationships within their evidential limits; retain uncertain semantic relationships as candidates until sufficiently validated or adopted within delegated authority. Authorization to adopt an inference does not make it a verified fact. Investigate conflicts, require authorization for intent-altering changes, and invalidate unsupported or superseded relationships while identifying affected downstream obligations. Do not require nontechnical users to manually wire ordinary technical relationships; communicate consequential unresolved choices in terms of intended outcomes (§5).

### Hybrid context assembly (O; decision 004)

Resolve mandatory obligations, applicable conditional obligations, dependencies, permissions and acceptance criteria deterministically from established relationships. Retrieve supplementary code, lessons and examples according to relevance and available context; exclude prohibited information according to scope and privacy. A contextualization model may translate resolved obligations into bounded builder instructions but shall not silently omit or redefine them. Check completeness of mandatory references and constraints before dispatch. Presence of a reference does not establish correct semantic interpretation; verify actual behavior (§16).

When mandatory context exceeds model capacity, further decompose work while preserving inherited obligations and integration criteria, select another authorized model, or report the limitation and block affected work. Context limits determine execution strategy, not which mandatory obligations may be discarded.

### Automatic ecosystem and stack selection (H)

Select languages, frameworks, platforms, architectures, and dependency strategies based on actual requirements, project context, existing conventions, and available capabilities. Routine selections should not require user intervention.

Prefer appropriate simplicity and established solutions. Do not introduce a Python backend, build generator, or heavyweight infrastructure into a static website merely because Beard-Harness implements itself in Python. Do not force a browser technology onto a native mobile application merely because a heuristic associates its game genre with web games.

Fixed historical technology mappings are possible starting points, not universal rules. Explicit user requirements and project-specific architectural constraints take precedence. Platform feasibility and significant trade-offs must be communicated.

## 8. Engineering lifecycle (O)

The lifecycle below defines responsibilities, not a required module layout or rigid sequence. Activities may recur as requirements, evidence, and user choices change.

1. **Discover:** Understand the desired product, constraints, existing assets, and intended experience.
2. **Specify:** Establish explicit and implied requirements, clarify consequential ambiguity, and record acceptance criteria.
3. **Design:** Establish a suitable architecture, technology stack, and deployment target.
4. **Prepare:** Plan implementation order, dependencies, verification strategy, resources, and risks. Identify dependencies and toolchains before installation, ask the user whether they prefer to install them independently or authorize Beard-Harness to do so, and provide suitable instructions for independent installation if needed. For a batch, complete the dependency preflight before starting unattended work (§10–11).
5. **Implement:** Build complete, connected, authorized functionality.
6. **Verify:** Establish whether behavior satisfies requirements and applicable quality criteria.
7. **Validate:** Exercise the actual experience and intended workflows when possible.
8. **Harden:** Assess and address authorized security, privacy, accessibility, reliability, and resource-management concerns.
9. **Deliver:** Prepare usable software for the intended environment and report limitations.
10. **Maintain:** Preserve project knowledge, support subsequent requests, and protect unrelated behavior.

Verification is a continuing engineering responsibility, not merely a final lifecycle stage. Define observable acceptance criteria and relevant failure conditions during specification and preparation; use evidence throughout implementation and hardening to guide corrections and establish readiness. A completed implementation step is not equivalent to an independently verified outcome.

Autonomous and collaborative workflows should share these responsibilities. The system must not treat a particular engineering step as complete solely because a model claims it is complete.

---

# Part III — Development and collaboration capabilities

## 9. Model interoperability, resource-aware execution, and hardware protection (O + H)

**Historical synthesis (H):** Beard-Harness should be independent of any particular inference engine or model provider. Support discovery and selection of compatible local models and optional authorized cloud models.

The user should be able to run suitable single-model or role-specialized workflows according to available hardware, model capabilities, and preferences. Planning, implementation, diagnosis, user communication, and visual assessment may benefit from different capabilities; specific role names and assignments are not mandated.

Beard-Harness shall make effective use of constrained consumer hardware, model contexts, and available computation. The orchestration layer should:

- Provide relevant context rather than repeatedly transmitting entire repositories.
- Enable bounded, authorized acquisition of additional source information when needed.
- Preserve consequential requirements during context reduction.
- Detect redundant or unproductive retries, reassess the approach, and escalate or stop when meaningful progress is not being made.
- Avoid unnecessary model calls and resource consumption.
- Respect time, inference, and cost budgets and communicate when limits prevent completion.

A larger model should not be necessary merely to ensure that deterministic operations, such as persistence or boundary checks, are performed correctly. Specific AST algorithms, cache formats, retry signatures, context windows, and budget defaults are architectural choices to evaluate, not mandatory solutions.

**Allocate inference to unresolved engineering work (O):** Prefer ordinary software execution for deterministic checks, rule enforcement, state management and other mechanically resolvable work. Use the resulting evidence to focus model context and reasoning on implementation, diagnosis and verification that require interpretation or synthesis. Reserve sufficient resources for verification and correction; do not consume the available inference budget solely on code production. Smaller models shall receive explicit requirements, applicable constraints and concrete verification evidence rather than being expected to reconstruct the entire engineering context.

Allocate effort according to uncertainty, project complexity, risk and the evidence still required. No fixed percentage of tokens, model calls or elapsed time is mandated for verification. Deterministic checks also consume resources and shall be proportionate; where budgets or hardware limits prevent adequate verification, preserve recoverable state and disclose the remaining uncertainty rather than reporting unsupported success.

### Capability-aware execution (O)

Assist users in selecting models appropriate to available hardware and assigned engineering responsibilities. Preserve technical users' authority over selection and configuration, and provide suitable defaults and guidance for users who delegate those choices. Assess suitability using demonstrated task performance, supported capabilities and resource constraints. Avoid arbitrary model-size or benchmark thresholds.

When repeated attempts fail to produce verified progress, investigate requirements, contextualization, task decomposition, tooling, execution conditions and verification before attributing failure solely to model capability. Where practical, correct these conditions or change the execution strategy within authorized scope. If available capabilities remain insufficient, stop unproductive retries, preserve completed work and communicate the limitation. Offer suitable local alternatives or optional authorized cloud assistance when relevant. Never silently introduce external dependencies, disclosures or financial costs. This is a supporting safeguard for exceptional or task-specific limitations, rather than an assumption that model capability is the principal source of engineering failures.

### Concurrent model operation (O)

Where hardware, inference infrastructure and model capabilities permit, support simultaneous operation of a smaller quantized model for Studio conversation, collaboration, progress explanations and routine questions while a larger model continues implementation or other demanding engineering tasks. Basalt, Strata and Colibri are owner-identified examples of inference infrastructure to investigate, not mandatory or independently verified solutions.

Coordinate model residency, context and execution scheduling within available VRAM, system RAM, CPU, thermal and other resource limits. The conversational model must be grounded in authoritative project state, relay authorized decisions, and avoid stale claims or conflicting unauthorized modifications. Preserve single-model operation when concurrency is impractical; communicate any limitation without misrepresenting the work's status.

### Consumer-hardware protection (O)

Beard-Harness shall account for sustained local inference and development workloads, including unattended runs. Monitor temperatures where supported and use hardware-appropriate limits and safe cooling/resumption policies. Coordinate thermal controls with model concurrency and preserve recoverable progress during interruptions. Do not assume that an available memory allocation is thermally safe.

The owner reports that the current implementation checks temperature between LLM calls and includes a Linux-only mechanism intended to pause active inference mid-stream. These are implementation leads, not independently verified capabilities.

**Proposed implementation-review safeguards:** Determine whether each mechanism actually reduces or suspends computational activity (rather than merely withholding streamed output). Investigate platform and engine support, appropriate configurable thresholds, hysteresis (resume at a suitably lower threshold), safe cancellation or suspension, and behavior when sensor readings or interruption mechanisms are unavailable. Report limitations; do not represent unsupported protection as active. Where an enabled hardware-protection condition cannot be maintained, stop or restrict affected work safely and explain why. Beard-Harness supplements, rather than replaces, hardware and operating-system protections. Users may adjust or disable application-level protection as specified in §5; autonomous components may do so only within delegated authority.

Resource management should consider GPU memory, system memory, CPU, temperature, disk space, model context, execution time and authorized network use as related constraints, without requiring a single monolithic resource-management module.

## 10. Project environments and dependency management (O + H)

**Owner direction (O):** Identify dependencies and toolchains appropriate to the target project and manage development and verification environments on the user's behalf where authorized. Before installing required dependencies, explain what is needed and ask whether the user wishes to install them independently or authorize Beard-Harness to handle installation. The choice shall be available without requiring technical knowledge.

- If independent installation is selected, provide actionable instructions tailored to the user's technical ability, including package or tool names, necessary versions, required transitive dependencies where relevant, appropriate environment, and verification steps. Confirm availability before dependent work begins.
- Support local-only workflows through already installed tools or locally obtained packages and installers where feasible, without requiring the harness to access the internet. Explain genuine offline limitations.
- If installation is authorized, install only within the appropriate project environment and declared scope, subject to applicable network permissions. System-wide changes, elevated privileges, and other consequential actions require separate authorization.
- Explicitly chosen standing installation preferences may reduce repeated routine questions for the authorized scope; newly discovered requirements outside that scope require clarification.
- If installation is declined or prerequisites are unavailable, report the limitation and consider suitable alternatives without silently changing the product.

**Historical synthesis (H):**

- Isolate project dependencies from the harness runtime, unrelated projects, and the user's global system environment.
- Prefer project-appropriate, reproducible dependency declarations and minimize unnecessary dependencies.
- Detect missing prerequisites and distinguish installed, available, unavailable, and failed setup states.
- Avoid unauthorized downloads or installation, and communicate actionable resolution steps.
- Assess relevant dependency security and distribution obligations.

The standard-library-only preference in historical prompts is a preference for simplicity in the harness, not a prohibition on third-party libraries or other ecosystems for target projects. The exact dependency policy for Beard-Harness itself remains subject to architectural review.

## 11. Authorized autonomous and batch development (O + H)

**Owner direction (O):** Accept externally prepared atomic tickets, collections of tickets, development roadmaps and specifications, including complete software-production specifications. Allow users to upload such material rather than requiring all planning to originate in Studio. Preserve approved requirements and architectural decisions, establish scope, assess dependencies, and clarify consequential ambiguity. An uploaded document is not, by itself, authorization for unrelated changes, installations, or external actions.

Before starting a batch, assess known dependency and toolchain requirements, available capabilities, verification prerequisites, permissions and blocking issues. If the harness has not been authorized to install dependencies, inform the user in advance which prerequisites they must obtain or install, provide instructions as needed (§10), and confirm availability before starting affected work. Newly discovered prerequisites shall be reported and the affected work paused or blocked when authorization or availability is missing. Do not repeatedly interrupt unattended work for dependencies that could reasonably have been identified during preflight.

**Historical synthesis (H):** Beard-Harness should be able to execute a sequence of authorized tasks with limited or no continuous human supervision. It should handle dependency ordering, task scope, blocking prerequisites, verification, and recoverable failures without requiring the user to manually advance every step.

Transitions from an approved plan to a queued project, from queue to active execution, from verification to completion, and from completion to delivery should be verified. The application should not report an operation as successful merely because it attempted it.

Batch feature requests should retain their individual requirements and dependency relationships. Failed or blocked work must not be represented as finished, and dependent work must not advance as though its prerequisites succeeded. Independent work may proceed where safe and appropriate.

**Failure containment (O):** Contain failures at the smallest reliably identifiable boundary. Reject or block affected work when its prerequisites cannot be established; continue independent work only where its validity, safety and authorization remain established. Fail fast at a broader boundary when shared prerequisites or input integrity cannot reliably be established. Preserve actionable diagnostics and truthful individual and aggregate outcomes.

Users shall retain meaningful ability to pause, stop, resume, and inspect authorized development. Unattended work must be bounded and must not bypass authorization, isolation, or engineering obligations.

### Resource-aware batch contextualization (O; decision 005)

Separate individual task context boundaries from model residency and scheduling. Where appropriate, prepare multiple work packages during one contextualization model residency and execute them during a subsequent builder residency, avoiding unnecessary model reloads. Use structured, recoverable intermediate artifacts (temporary JSON is the owner-proposed candidate representation), not a replacement for authoritative requirements. Preserve per-task identities, dependencies, source provenance, resolved obligations, preparation status and relevant source/interface versions or equivalent validity evidence.

Persist prepared work atomically and isolate it by project. Validate artifacts before consumption and reconcile their state after interruption. Retain batch information until affected work has been acted upon and its disposition durably recorded; do not retire artifacts still needed for execution, recovery or applicable audit obligations. Revalidate or selectively recontextualize affected packages when requirements, interfaces, source content or relevant evidence change. Unrelated repository changes alone shall not force wholesale batch regeneration. Exact schema, batch size, residency strategy, retention details and invalidation mechanisms remain open; measure actual resource benefits rather than assuming them.

### Dependency-aware execution scheduling (O; decision 007)

Distinguish prepared work (instructions available), eligible work (verified prerequisites satisfied), and executable work (required resources, permissions and workspace conditions available). Resolve eligibility deterministically; prioritize eligible work adaptively within user-authorized policy, considering dependencies, priorities, model residency, hardware limits, workspace conflicts and corrective work. Model recommendations may inform priority but cannot waive prerequisites. Block affected dependent work on failed, uncertain or unsatisfied prerequisites; allow independent work to continue where safe and authorized. Dependency independence alone does not establish safe concurrency: assess shared files, mutable resources and integration constraints. Preserve truthful task and batch outcomes and recoverable blocked work (§25).

## 12. Collaborative engineering and developer interaction (O)

Beard-Harness shall support interactive software development for users who wish to participate directly, including through integration with external development environments such as Visual Studio Code or equivalent internal capabilities.

Technical users should be able to inspect, discuss, modify, and direct implementation choices without losing access to automated engineering. Source inspection, change review, debugging, testing, and direct participation should be available where appropriate.

Human-authored changes are legitimate project changes. The system shall reconcile its understanding with those changes and shall not silently overwrite or reverse authorized user work. Users may transition between autonomous and collaborative development throughout a project. Where concurrent local inference is feasible, a smaller conversational model should keep Studio and collaborative interaction responsive while larger-model implementation proceeds (§9).

### Proposed pair-programming capabilities (H)

Support context-aware discussion of selected code, reviewable change proposals, guarded application of changes, scoped test execution, failure diagnosis, and reversible edits. A lightweight built-in workspace interface may complement an external IDE, without becoming an unnecessary reimplementation of a full IDE. Proposed changes should be based on current project state, not stale context.

## 13. External application integration and interoperability (O)

Beard-Harness shall support extensible integration with professional tools through appropriate standardized or application-specific interfaces, including the Model Context Protocol (MCP).

Users should be able to incorporate existing assets, workflows, expertise, and software without abandoning familiar applications, such as Unreal Engine, GIMP, video editors, and development environments.

Where supported, interactions may include coordinating development activities, inspecting outputs, using application functionality, and incorporating resulting assets into managed projects. Integrations remain optional unless required by the target project and shall respect authorization, project boundaries, asset ownership, privacy, and security.

Do not unnecessarily reproduce functionality already available through suitable external applications.

### Integration safeguards (H)

Discover tool capabilities, constrain enabled tools and their authorized project scope, bound operations, handle external failures, and protect credentials and sensitive output. An enabled MCP server must not automatically gain unrestricted access to the host or project. Tool descriptions and returned content are not automatically trusted user instructions.

Unreal Engine is a candidate integration and reference scenario, not the sole target. The supported protocols, transports, plugins, and isolation mechanisms remain architectural decisions.

## 14. Repository-based human-AI collaboration (O)

Beard-Harness shall support multiple contributors independently operating their own local instances while collaborating on a shared software project. Public or private GitHub repositories shall be supported as shared project-state and source hosting. A human-readable Markdown or CSV ticket tracker with assignment tags is a sufficient starting point; a dedicated collaboration server, custom state-replication protocol, or peer-to-peer compute pool is not required.

**Scope correction:** The earlier peer-to-peer workload-distribution proposal came from an unvetted AI-generated future prompt and exceeded the owner's intent. The goal is distributed development, not distributed inference or automatic allocation of computation across contributors' machines.

The collaboration workflow shall:

- Respect human and AI-assisted task assignments, dependency readiness and active work.
- Use conventional version-controlled synchronization and reviewable integration of independently developed changes.
- Make conflicting assignments or overlapping edits visible and support safe reconciliation without silently overwriting contributor work.
- Preserve project-specific knowledge and shared requirements while keeping local profiles, private conversations, credentials, and unrelated project data out of shared repository state.
- Require appropriate authorization for repository access, pushing changes, publication, and other consequential external actions.
- Avoid unnecessary coordination infrastructure. Prefer standard Git workflows and sufficiently simple, human-readable shared project state.

**Open implementation question (?):** Evaluate how assignment conflicts, stale state and simultaneous claims can be handled using ordinary repository workflows. Establish what the tracker can and cannot guarantee, and introduce additional coordination only if justified. GitHub support is intended; portability to other compatible Git hosts is a possible later design consideration.

### Optional contribution accounting (?)

Consider a per-project opt-in capability for approximate, transparent contribution records. It may help a commercial team understand the work carried out by participants, including manual work and imported assets, AI-assisted implementation directed by individuals, planning, reviews, testing, maintenance, and voluntarily contributed resources.

A contribution tally is not an objective measure of ownership, value or entitlement. Lines of code, commits, time, ticket counts and generated output are imperfect proxies. Manually produced work and imported work must be representable rather than systematically undervalued in comparison with automated work.

Investigate usefulness, privacy, visibility, consent, correction, gaming incentives, weighting and attribution before adopting a feature. Any enabled accounting should be disclosed to participating contributors and governed by team-agreed rules. Do not automatically turn metrics into equity, profit shares, or compensation decisions; they may inform a team's independently agreed arrangements. Project-level enablement, method and whether to implement this feature at all remain open.

## 15. Creative production and asset integration (H)

Beard-Harness should support complete user-facing products, including suitable creative assets, through a combination of:

- Human-created or user-supplied artwork, audio, video, models, and other resources.
- Appropriate original procedural assets, including interface graphics and sound effects.
- Authorized local or optional external generation tools.
- Existing professional creative applications and their supported export workflows.

Manage, inspect, incorporate, preview, and verify the use of assets within the resulting product. Preserve user-provided assets and their provenance, and detect missing or invalid references rather than delivering broken placeholders.

An asset-generation method is appropriate only when it satisfies the project requirements. Failure of a chosen tool must not silently substitute an incompatible visual or audio result. Where appropriate, make audio controllable, provide meaningful alternative descriptions, and preserve intended visual identity.

Track origins, creator or source, relevant licenses and permissions, and attribution obligations where available. User-supplied material is not automatically cleared for redistribution. Original and appropriately authorized assets should be favored.

---

# Part IV — Verification, protection, and delivery

## 16. Testing and functional verification (O)

Testing shall address intended behavior, relevant failure conditions, and consequences of failure. The strategy shall reflect project scope, complexity, risk, and operating environment rather than rely on a fixed number of tests or a uniform recipe.

Verification shall demonstrate meaningful observable outcomes across relevant application layers. For example, a remove button must update the authoritative underlying data, not merely hide an item in the interface; saved state must also reflect the change when persistence applies. A successful HTTP response, an existing button, or execution without exceptions is insufficient evidence on its own.

Preserve existing meaningful test assertions and unrelated functionality during maintenance, verify newly requested behavior, and assess regressions. Evaluate project completion against requirements and applicable quality criteria, not solely against test counts or successful code execution.

Apply the responsibility boundary verification obligation in §3. Where components exchange configuration, commands, data or results, test the actual handoff and its downstream effect, including relevant failure conditions. Isolated tests and mocked interfaces complement, but do not substitute for, representative integration evidence.

### Verification-first allocation of engineering effort (O)

Distinguish complementary forms of assurance according to the evidence each can establish:

- **Deterministic verification:** Exercise mechanically decidable obligations and outcomes using appropriate tests, contract checks, static analysis, invariant checks, permission enforcement and other reliable software mechanisms. Verify these mechanisms against representative violations; their existence alone is not proof of enforcement.
- **Semantic verification:** Compare actual behavior with authoritative user requirements and authorized implied functionality, including interactions across components and parent-level outcomes. Use model-assisted analysis where necessary, grounded in observable evidence rather than self-reported implementation success.
- **Experiential verification:** Exercise representative user workflows, GUI behavior, accessibility and usability in the intended environment where practical (§17). Combine mechanically observable checks with model-assisted or human assessment where judgment is required.

These are complementary responsibilities, not mutually exclusive categories or mandated subsystems. Prefer reliable mechanical evidence when available, and make uncertainty and limitations of interpretive assessments explicit. Preserve the distinction between an attempted implementation, a passed check, and a verified requirement. Where an outcome fails verification, use the applicable rule or requirement and the observed failure to focus corrective action, then reverify affected behavior and relevant regressions. If adequate evidence cannot be obtained within the authorized constraints, report incomplete verification rather than treating the absence of a detected fault as proof of success.

### Test validity and verification boundaries (O)

- Identify the requirement, actual components exercised, substituted components and observable outcome for consequential verification. Mocks, stubs and fakes are legitimate isolation tools; their use limits the conclusions that may be drawn.
- Where correctness depends on a component handoff, exercise the real sender, receiver and relevant downstream behavior in representative integration tests. Substitute unrelated external dependencies when necessary for deterministic, safe or economical execution without replacing the behavior under verification.
- Challenge tests against plausible defects: ignored inputs, unchanged defaults, incorrect targets, missing persistence, failed handoffs and other relevant failure modes. Use contrasting inputs and controls where a single expected value could pass coincidentally.
- For defect corrections, where practical, establish that the regression test fails against the defective implementation for the intended reason and passes after correction. Setup errors, unrelated exceptions and weakened assertions do not establish this evidence.
- Establish that test fixtures and preconditions actually represent the distinct conditions claimed, including absent, explicit and default inputs where relevant. Distinguish absence of an observable effect from evidence that an operation did not execute; use direct observation of invocation or equivalent evidence when nonexecution is required.
- Verify semantic invariants across resolved state, including relationships, ordering constraints and mutually exclusive values. Exercise combinations that are individually valid but collectively invalid where applicable, and verify rejection before dependent execution.
- If representative verification is unavailable, disclose the unverified boundary and limit completion claims accordingly. Apply these obligations proportionately during test design, implementation, maintenance and review, including tests generated by Beard-Harness.

### Verification independence and integrity (O)

Establish acceptance criteria and applicable verification obligations from authoritative requirements before assessing implementation success. Protect their integrity throughout execution. The implementation process shall not independently weaken, remove or replace applicable assertions, checks, fixtures or standards in order to obtain a passing result, or alter the interpretation of user intent to accommodate a defective implementation.

Test creation and legitimate test maintenance remain normal engineering work. A change to an established verification obligation shall retain its relationship to the requirement, preserve or explicitly supersede the prior evidence and record the rationale. Review changes for semantic equivalence or justified changes in intended behavior under the applicable owner authorization or valid delegated authority. Distinguish an approved correction to an inaccurate test from an unauthorized reduction of assurance. Preserve meaningful negative cases and regression coverage.

Use proportionate separation between implementation and acceptance decisions, with enforceable controls wherever practical. Establish independently observable evidence and assess the verification artifacts themselves for relevant failure modes, including altered expectations, skipped checks, replaced integrations, manipulated outputs and bypassed gates. Independence is a responsibility and authority boundary that can be supported by deterministic controls, separate review and existing authorization mechanisms. It does not mandate a second model, a separate hardware device or manual approval for every routine test edit.

### Verification evidence validity and expiration (O)

Associate consequential verification results with the relevant requirement and acceptance-criteria revision, tested artifacts or source state, applicable configuration, dependencies, environment, verification method and outcome. Retain sufficient provenance to establish whether that evidence remains applicable to the current claim, proportionate to the risk and available resources.

Changes to a requirement, implementation, shared dependency, interface, build configuration, verification method or operating environment may invalidate evidence. Use known relationships and observed changes to identify affected outcomes. Reuse evidence when its applicability is established and selectively reverify affected requirements, including parent outcomes and relevant regressions. If dependency or impact information is incomplete, broaden verification or identify the affected evidence as uncertain. Do not regard an unchanged individual file or a historical passing result as sufficient assurance of current behavior.

Distinguish at least the following logical verification dispositions where applicable:

| Disposition | Meaning |
| --- | --- |
| Unverified | Adequate applicable evidence has not been obtained. |
| Verified | Applicable evidence supports the stated outcome within its identified boundaries. |
| Stale | A relevant change or elapsed validity period may have invalidated previously applicable evidence. |
| Failed | Applicable evidence demonstrates that an intended outcome or required check was not satisfied. |
| Inconclusive | Available evidence cannot establish the claimed outcome. |

These distinctions describe evidence and its applicability, without prescribing a storage schema, fixed expiration period or exclusive state machine. Preserve past results and their provenance. Determine current acceptance from applicable evidence rather than carrying forward a previous verified status automatically.

### Requirements and execution assurance (O)

Verify parent outcomes independently of child completion, including integration and inherited obligations. Exercise context assembly with mandatory obligations under constrained context budgets, stale mappings and conflicting or uncertain relationships. Test selective batch invalidation, retention and recovery, dependency blocking and safe continuation of independent work. Use representative interruption and retry cases across persistence, implementation, verification, commit and status boundaries; check for duplicate effects, lost work and false completion. Report unverified boundaries rather than treating structural graph consistency or passing isolated tests as proof of system behavior.

### Policy enforcement verification (O)

Test enforceable controls with representative noncompliant actions and outcomes, including ignored instructions, repeated violations and failed corrective attempts. Verify prevention or containment, accurate reporting, preservation of authorized state and successful correction where possible. A model receiving or repeating a rule is not evidence of compliance. Disclose limits of mechanical checks and distinguish detected violations from uncertain semantic judgments.

### Verification approach (H)

- Prefer behavior-based acceptance criteria and tests independent enough to challenge incorrect implementation.
- Distinguish instruction verification (the model receives a rule), enforcement verification (the system detects or rejects violations), and product verification (the outcome actually works).
- Use deterministic test fixtures and isolation where useful, supplemented with real integration and representative end-to-end tests.
- Apply test-first or red-first development where it is suitable. A coverage metric is supporting evidence, not proof of semantic correctness or a universal requirement for every ecosystem.

The historical absolute line-coverage gates, frozen prompt strings, and zero-skips conventions warrant examination rather than automatic preservation or removal. Any change to an existing test expectation must be justified by intended behavior.

## 17. GUI, accessibility, and experiential validation (O)

User-facing applications shall undergo appropriate runtime interaction and visual or experiential evaluation. This includes navigation, intended workflows or gameplay loops, responsiveness, readable presentation, accessibility, contemporary design quality, and consistency between displayed and underlying state.

Source inspection alone is not sufficient evidence of GUI success. If runtime or target-device verification is unavailable, report the limitation rather than claiming that verification passed.

### Accessibility and inclusive design (O)

Accessibility shall be incorporated by default, without requiring users to request it or possess accessibility expertise. Treat it as a responsibility throughout discovery, design, implementation, verification, and maintenance.

- Identify relevant needs across visual, auditory, motor, cognitive, speech, and other accessibility domains.
- Provide suitable accessible interaction patterns, controls, readable presentation, and compatibility with assistive technologies.
- Incorporate appropriate options and alternatives, such as scalable text, high contrast, non-color-only cues, keyboard or alternative input, captions, and reduced motion where applicable.
- Apply relevant standards and platform guidance, using appropriate automated and interactive verification.
- Preserve existing accessibility support and avoid new barriers during maintenance.
- Report unresolved limitations and distinguish verified accessibility from assumptions.

Accessibility is proportionate to the product, but shall not be omitted simply because it was not requested. Implement appropriate accessible defaults without burdening the user with routine choices. If an accommodation conflicts with essential functionality, consider alternatives and clarify only when necessary.

**Historical synthesis (H):** Automatically recognize projects requiring user-facing verification and initiate appropriate visual or interaction checks. A specific web entry-point detector or screenshot reviewer is only one possible implementation. Native platforms, games, different devices and input methods may require different verification adapters.

## 18. Security, privacy, and reliability (O)

Assess generated and modified software for security, privacy, reliability, and resource-management risks appropriate to its intended local or cloud operating environment.

Relevant assessments shall include data handling, dependency risks, access control, concurrency and race conditions, memory and resource leaks, failure handling, persistence, and deployment configuration.

The system shall distinguish verified properties from assumptions, communicate unresolved risks and limitations, and avoid unsupported assurances that arbitrary software is completely secure or defect-free.

### Proposed privacy and operational safeguards (H)

- Avoid unrequested telemetry, third-party tracking, or external data disclosure; minimize personal data and unnecessary network dependencies.
- Handle contact details, credentials, saved state, and application data appropriately for the project. Anti-scraping measures and contact forms must be evaluated for their actual limitations, not treated as guarantees.
- Use platform-appropriate storage for application data and protect data integrity, including during interruptions or corrupt-state recovery.
- Separate the permissions of Beard-Harness, connected tools, and generated or imported executable code. Development workspaces and Git isolation alone do not constitute security sandboxes.
- Establish enforceable boundaries around reads, writes, execution, credentials, and other host resources.

For existing software, discovering an unrelated weakness does not automatically authorize modification. The handling of unrelated critical vulnerabilities and delivery readiness remains an explicit open policy decision.

## 19. Connectivity, permissions, and ethical safety

### Local-first and explicit authorization (O)

Model inference and development occur locally by default, with optional cloud integration. External services shall not silently replace local operation or bypass user authorization.

### Instruction authority and untrusted information (O)

Information entering Beard-Harness shall acquire instruction authority only through its authorized source, role and scope. Distinguish user-approved requirements, delegated decisions, project guidance, model-generated proposals and external observations. Imported repositories, Markdown documents, downloaded skills, tool results, terminal output, web content, collaborator contributions and other model outputs may contain useful guidance or evidence alongside misleading or hostile instructions.

Receiving, retrieving, quoting, summarizing, indexing or passing information between models shall not itself grant authority to alter project requirements, weaken safeguards, expand permissions, access private resources, change the host, or take external actions. Authorized adoption of project guidance or skills shall remain possible within their appropriate scope. Resolve conflicting instructions according to established authority and escalate consequential unresolved conflicts. Preserve sufficient provenance through context assembly and compaction to retain these distinctions.

Apply enforceable authorization and resource boundaries to proposed actions independently of the model's interpretation of acquired content. Verify representative attempts to cross authority and project boundaries, including indirect prompt injection through tools and documents, as part of the applicable containment and verification strategy. Do not assume that an instruction-classification prompt alone guarantees safety. See §§5, 7, 18 and 24.

### Proposed granular permissions (H)

Treat the following as distinct activities, not a single global “online” permission:

| Activity | Authorization concern |
| --- | --- |
| Local inference | Access to local inference services and resources. |
| Cloud inference | What prompts, code, preferences, or data leave the machine. |
| Web research | What external information may be retrieved. |
| Dependency management | What may be downloaded, installed, or executed. |
| External applications | Specific connected tools and allowed actions. |
| Collaboration | Which contributors or nodes may access which project resources. |
| Distribution | Where artifacts may be uploaded, shared, or published. |
| Target software networking | What communication the resulting application requires or permits. |

The historical web policy proposed off by default, approved official documentation, ask-first approval, and broader public-web access. This is a useful candidate policy; the exact modes, consent lifetime, and enforcement mechanisms require review. Broader access does not authorize arbitrary data disclosure, private-network access, or actions outside project scope.

### Ethical and artifact safety (H)

Maintain transparent boundaries against clearly harmful or unauthorized software and conduct. Communicate restrictions concisely and offer legitimate alternatives where appropriate. Account for authorized defensive and other legitimate dual-use purposes.

Inspect generated artifacts for relevant malicious or unsafe behavior as a further defensive layer. Static pattern checks, model judgments, and passing tests are not proof of harmlessness. Safety controls should be proportionate, explainable, and supported by meaningful verification.

## 20. Packaging, preview, release readiness, and distribution (H)

Delivery should produce usable software in a form appropriate to the project and its intended environment, not merely source files that the user must learn to assemble.

Support appropriate preview or launch, documentation, dependency setup, and packaging or export. The user should be able to inspect the result and understand how to use it. For distribution destinations, provide authorized preparation and publication where supported, while communicating platform, signing, licensing, or toolchain limitations.

Before delivery or distribution, evaluate applicable readiness concerns:

- Functionality, accessibility, and intended platform compatibility.
- Security, secrets, privacy, network behavior, and data disclosures.
- Dependency security, reproducibility, and licensing obligations.
- Resource and concurrency management, first launch, state persistence, and failure recovery.
- Documentation, credits, asset provenance, and redistribution permissions.
- Separation of release artifacts from internal logs, private profiles, credentials, development caches, and other unnecessary internal material.

Private use, team use, public distribution, and commercial distribution may have different obligations. Private use is not a blanket permission to use protected material; public or commercial use may legitimately include appropriately licensed assets. Do not claim that a manifest, static audit, or a generated disclosure establishes legal clearance.

Offer a clear account of findings, severity, available remediation, and remaining limitations. Do not silently publish or change distribution scope. The precise policy determining which findings block release versus require review remains open.

---

# Part V — Persistence, orchestration, and maintenance

## 21. Project continuity and knowledge representation (O)

Projects shall retain durable, human-readable engineering knowledge sufficient to support continued maintenance independently of individual model sessions. This includes, where applicable, product vision, requirements, architecture, significant decisions, verification strategies and evidence, and development history.

Maintain this knowledge in human-readable, version-controllable documents. VISION and ARCHITECTURE Markdown documents reflect the intended approach. Related information should evolve alongside authorized changes while preserving the distinction between original intent, subsequent requirements, observations, and engineering decisions.

The precise files, storage mechanisms, granularity, and retrieval strategy should be established through review of existing implementation; do not introduce duplicate documents before determining what the current system already records.

**Architectural investigation (?):** Project continuity and knowledge representation are foundational dependencies of planning, maintenance, context selection, collaboration and verification. The owner explicitly identifies the possibility that the existing subsystem may require a complete rework. Examine the actual representation, provenance, authority, versioning, retrieval, reconciliation, isolation, and handling of obsolete or conflicting knowledge before choosing a design. Retain sound mechanisms if possible, but do not preserve the existing structure merely because it exists. Any redesign requires evidence, a coherent migration and preservation strategy, and separate owner authorization.

## 22. Importing existing software (O)

Import shall be non-destructive by default. Inspecting software does not authorize changes to its source code.

During import, Beard-Harness shall:

- Establish the project's functionality, architecture, dependencies, conventions, and intended use.
- Inspect existing documentation, tests, and implementation as evidence of design intent.
- Distinguish documented or confirmed intent from observed behavior, inference, and unresolved uncertainty.
- Establish a behavioral and verification baseline where reasonably possible.
- Preserve existing documentation and reconcile discrepancies without silently overwriting established intent.
- Establish sufficient project-specific engineering context to support subsequent work.

An observed defect must not automatically become an intended requirement merely because it exists in the source. Imported code and scripts should be treated as untrusted until appropriately assessed. Inspection, execution, and modification are different operations with different consequences.

## 23. Minimum necessary change (O)

Changes to existing source code shall be limited to those necessary to fulfill the authorized request, including supporting implementation and verification work directly required by that request.

Preserve unrelated functionality, architectural decisions, data integrity, compatibility, and meaningful test assertions unless a change is necessary to the authorized request and appropriately justified.

Unrelated defects, vulnerabilities, architectural weaknesses, and opportunities for improvement shall be recorded separately rather than automatically expanding scope. Do not perform unrelated refactoring, dependency replacement, feature expansion, or architectural migration because the model prefers an alternative.

Minimum necessary change concerns scope, consequences, and behavior, not simply the smallest possible line count.

**Application to Beard-Harness itself:** The current harness architecture was developed rapidly using AI-generated prompts. The owner explicitly permits justified structural changes. This principle does not forbid refactoring when structural improvement is the authorized objective. It does prohibit unreviewed scope expansion and gratuitous destabilization.

## 24. Knowledge isolation and reusable expertise (O + H)

**Owner direction (O):** Maintain distinct boundaries between universal engineering principles, the harness's own implementation constraints, and individual target-project requirements. Harness-specific constraints shall not be imposed on unrelated projects. Project-specific requirements shall not leak into other projects, and self-development shall not compromise their independence.

Existing BASE_ARCHITECTURE, HARNESS_ARCHITECTURE, and CUSTOM_ARCHITECTURE documents are evidence to inspect when reviewing these boundaries; their current organization is not prescribed as the final architecture.

**Historical synthesis (H):** The reviewed prompts suggest additional scopes that should be distinguished:

| Knowledge scope | Purpose and boundary |
| --- | --- |
| Shared engineering obligations | General principles applicable where relevant, without prescribing one stack to every project. |
| Harness-specific knowledge | Beard-Harness's own implementation, design and self-development constraints. |
| Project-specific knowledge | Requirements, architecture, code, decisions and history belonging to one project. |
| User communication profile | How to explain and collaborate with a particular user. |
| User product preferences | Opt-in recurring preferences, subordinate to explicit project requirements. |
| Reusable skills | Downloadable model instruction sets for performing tasks consistently and professionally. |
| General engineering lessons | Abstracted, reusable knowledge derived from verified experience; no unintended project-specific disclosure. |
| Operational measurements | Potentially reusable non-project-content timing and resource measurements. |

Provide efficient, bounded retrieval of relevant knowledge, preserving authoritative requirements and observing access and project boundaries.

### Downloadable model skills (O)

Skills are reusable, downloadable instruction sets for models that describe how to perform a task, domain procedure, or engineering workflow with greater consistency and professionalism. They are distinct from tools (executable capabilities, including MCP tools) and engineering lessons (knowledge generalized from development experience). Support selecting and using applicable skills while respecting user requirements, project boundaries and instruction precedence. Downloading a skill is subject to connectivity and authorization controls. A skill is guidance, not permission to execute an action, and downloaded instructions must not bypass safety or scope restrictions.

Review the existing skills folder and selection/injection behavior before deciding whether structural changes are needed.

The historical AST symbol graph, cached subgraphs, bounded read requests, opt-in preferences file, and Markdown skills discovery illustrate possible mechanisms. The effectiveness of those mechanisms and their support for non-Python projects must be investigated before deciding whether to retain, extend, or replace them.

### General engineering lessons and anonymized reuse (O)

Preserve generalizable engineering lessons acquired through development and verification and apply them to subsequent projects when relevant. A human-readable lessons-learned Markdown document is a candidate representation; the specific storage, review and retrieval mechanism remains an architectural decision.

Distinguish transferable principles or patterns from the original project material that informed them. Code, prompts, project-specific lessons and other relevant project experiences may be locally analyzed to derive useful general engineering patterns. Scrub project identifiers, private history, secrets, proprietary details and project-specific requirements; abstract the result so it does not reproduce or reveal the originating project or identify its users. Raw code, prompts, private histories or project-specific requirements must not be carried into unrelated projects or sent externally without appropriate authorization. Authorized anonymized patterns are not categorically excluded from reusable engineering knowledge.

Where practicable, retain the cause, general solution, conditions of applicability, supporting verification evidence and limitations of a lesson. Avoid converting an isolated successful approach into a universal constraint. A lesson shall not override explicit user requirements, target-project architecture, or applicable safety obligations.

Numeric operational measurements may also be reused within appropriate boundaries without disclosing project content.

**Open decision (?):** Determine how lessons are extracted, scrubbed, validated, stored, retrieved, corrected and promoted, including what to do when anonymity or applicability cannot be established. Investigate the existing memory architecture and choose reliable knowledge-precedence and isolation mechanisms. General engineering learning itself is an owner requirement, not an unresolved question.

## 25. Recovery, reversibility, and operational transparency (H)

Autonomous or collaborative development should be recoverable and understandable.

- Preserve checkpoints or other suitable recovery points before consequential changes and support straightforward restoration.
- Protect uncommitted human work, persistent application data, and external assets from unintended loss.
- Bound execution, track meaningful progress and blocked work, and recover from interruption where possible.
- Report actual state, failures, incomplete work, and available recovery options in plain language, with technical detail available on demand.
- Permit users to preview results, inspect changes, and ask questions while development proceeds without unnecessarily interrupting execution.
- Retain relevant conversational context across plan approval, execution, reloads, and subsequent sessions. Apply appropriate privacy, retention, and access controls.
- Where useful, estimate progress and remaining time from evidence, recalibrate as conditions change, and communicate uncertainty rather than making unsupported completion promises.

Git tags, worktree commits, runtime overlays, logs, task budgets, transcript archives, and numeric historical timing measurements are possible mechanisms found in prior prompts. None alone proves full recovery or accurate progress.

Operational telemetry should be limited, appropriately protected, and useful for local resource management. It shall not silently create external analytics or leak project contents across contexts.

### Transactional completion and acceptance (O)

Define the applicable milestones and acceptance obligations for each authorized unit of work and its delivery context. Distinguish implementation, verification, integration, persistence, delivery and acceptance as logical milestones. A milestone shall be claimed only when its own prerequisites and relevant evidence are satisfied. Their order and applicability depend on the workflow. Routine delegated development need not wait for separate manual approval at every milestone.

Completion shall be derived from reconciled evidence of the required milestones. A rejected required commit, failed integration or packaging operation, stale verification result, interrupted persistence operation or other unmet prerequisite shall prevent the corresponding completion claim. Preserve successful independent work and accurately report the outstanding condition. Where a user authorizes proceeding with an acknowledged limitation, retain the limitation and the unmet verification or acceptance obligation in the record instead of labeling it verified.

Coordinate durable state transitions and consequential effects so that a partial operation cannot silently become successful or cause duplicate effects after restart. Where a single atomic transaction is unavailable, use appropriate durable intermediate state and reconciliation. Maintain truthful completion status across interface, queue, execution, persistence and recovery boundaries. Exercise failed commits, interrupted writes, failed deliveries and inconsistent state through representative tests. See §§11, 16 and 25's evidence-reconciled execution recovery obligations.

### Evidence-reconciled execution recovery (O; decision 006)

Treat persisted checkpoints as records, not unconditional proof of completed operations. Before resuming interrupted work, reconcile recorded state against observable evidence appropriate to the operation, including workspace changes, Git history, verification results, batch artifacts and active processes. Distinguish completed, incomplete, inconsistent and uncertain operations; resume from reliably established boundaries, repair recoverable inconsistencies within authority, and escalate unresolved uncertainty before dependent work proceeds.

Preserve completed contextualization and implementation work across intentional pauses, shutdowns and unexpected interruptions. Use atomic persistence and safe repetition (idempotency) where practical; otherwise reconcile effects before retrying to prevent duplicate tickets, commits or other consequential actions. Protect human work and non-Git data. Balance checkpoint frequency against overhead, recovery granularity and consequences of lost progress, including long intervals between checkpoints. Never infer successful verification, delivery or commit solely from a status flag. Retire intermediate artifacts only after durable disposition and satisfaction of recovery and applicable audit needs (§11).

---

# Part VI — Acceptance scenarios and architectural direction

## 26. Reference acceptance scenarios

These are illustrative acceptance scenarios, not individual implementation tickets or exhaustive test cases. They establish what successful behavior should look like without prescribing a specific technology.

### A. Mahjong Solitaire — new project (O)

A nontechnical user requests an iPad Mahjong game with readable, high-contrast tiles, no ads, no user-data collection, no timer, and the ability to clear the board themselves one tile at a time after victory rather than automatic clearing.

Infer essential controls such as starting or leaving a game, valid game rules and win behavior, and appropriate accessibility options. Evaluate optional features such as a scoreboard against the requested relaxed experience rather than automatically introducing competitive features. Verify touch interaction, game state, privacy constraints, accessibility and the actual gameplay loop. Respect the native platform request; disclose unavailable compilation, signing, or device-testing capabilities instead of substituting an unrelated web build without agreement.

### B. Portfolio website — delegated autonomy (O)

A user supplies their name, profession, contact information and project links, then delegates remaining routine design decisions.

Proceed without unnecessary questions. Choose appropriate simple technologies, responsive layout, readable typography, navigation, accessible controls, accurate content, and privacy-conscious contact handling. No unnecessary backend, telemetry, or heavyweight test infrastructure. Verify rendered output, links, layout and accessibility. Publication and additional personal-data disclosure are separately authorized actions.

### C. Existing application — import and maintenance (O)

Import existing software and add a narrowly requested feature without changing unrelated functionality. Establish existing behavior, architecture and verification baseline; preserve documentation and distinguish inferred intent from observed defects. Make only necessary changes and verify the feature and relevant regressions.

For a previously managed Mahjong game, larger tiles and an undo button shall not introduce a timer, advertising, tracking, or altered board-clearing behavior. The undo control must actually restore the intended game state.

### D. Collaborative creative development (O)

A game developer uses Unreal Engine, creates textures in GIMP, imports existing art and audio, and sometimes edits code directly in VS Code.

Respect the user's technical and creative decisions, use connected tools within their granted capabilities, preserve manual changes, integrate actual assets, explain unfamiliar engineering concepts at the appropriate level, and verify both resulting gameplay and applicable quality obligations. The user can switch between directing development and delegating it.

### E. Resilient unattended development (O + H)

A user uploads several externally prepared tickets or a complete specification and authorizes a local overnight build. Before starting, Beard-Harness identifies dependency requirements and either obtains installation authorization or provides independent installation instructions and confirms readiness. The system preserves requirements and progress, honors execution and thermal boundaries, recovers from or reports blocked tasks, advances eligible independent work, and distinguishes completed from incomplete work. Where hardware permits, a smaller conversational model remains available while implementation continues. On return, the user receives trustworthy summaries, verification evidence, and recovery options.

### F. Shared development and controlled distribution (O + H)

Several contributors use independent local Beard-Harness instances, a shared public or private GitHub project repository, and a Markdown or CSV assignment tracker. The system respects active work, handles conflicting assignments and edits safely, verifies proposed integration, and prepares an appropriate release package. No remote compute-sharing infrastructure is required. Private profiles, unrelated knowledge, credentials and internal artifacts are not exposed. Distribution obligations and unresolved findings are visible, and publication occurs only with appropriate authorization.

### G. Privacy-preserving accumulated competence (O)

A user is asked whether a recurring preference should be remembered and is told it remains local and private. They approve storage without authorizing external transmission. Separately, Beard-Harness identifies a generalizable engineering lesson from a completed project, removes sensitive and project-specific details, verifies its applicability where possible, and applies the abstracted principle to another relevant project. Neither the user's private profile nor the original project's raw materials are exposed to the unrelated project.

## 27. Architectural review principles

The product vision is independent of the current code layout. The historical prompts were generated during rapid development and often proposed an implementation alongside a desired outcome. A module name, function signature, threshold, or frozen string in a historical prompt is not necessarily an architectural requirement.

Review the current system for:

- **Cohesion and coupling:** Are responsibilities grouped meaningfully? Are parts of the system unnecessarily dependent on each other?
- **Deterministic enforcement versus model guidance:** Is a critical rule merely in a prompt, or is compliance checked and enforced?
- **State and authority:** Where is authoritative project, queue, user, and execution state stored? Are transitions recoverable and truthful?
- **Boundaries:** Do configuration, instructions, knowledge, permissions, and execution stay within their intended scopes?
- **Integration and extensibility:** Can models, tools, project ecosystems, and verification methods evolve without excessive changes to unrelated code?
- **Verification effort and model dependence:** Which engineering obligations can be resolved or enforced mechanically, and where is inference genuinely necessary? Does verification establish intended outcomes and expose incorrect implementations rather than merely confirm compliance?
- **Real-world evidence:** Do tests demonstrate the claimed behavior, including integration and acceptance outcomes?
- **Portability and efficiency:** Can ordinary users operate the system with the resources and prerequisites appropriate to their projects?
- **Technical debt:** Do repeated rapid-development additions create unnecessary complexity, duplication or fragile dependencies?

**Configuration responsibility (O):** Use centralized configuration resolution with component-specific interpretation and domain validation. Define host, user, project and run scopes, explicit precedence and authorized overrides. Transfer effective settings reliably across process boundaries; do not conceal configuration failures through silent fallback. Evaluate the existing configuration mechanism before introducing new infrastructure. Final schema, precedence details and transfer mechanisms remain subject to contextual inspection and owner adjudication. Shared configuration validity rules shall have an authoritative implementation; consuming components shall enforce its results before affected execution. Validate effective configuration after resolution and merging, including cross-field invariants, rather than relying solely on validation of individual inputs. Apply the same principle to other resolved domain state where appropriate (§§3, 16).

**Closed-loop enforcement architecture (O):** Distinguish three logical responsibilities: policy resolution determines applicable rules, scope and authority; policy enforcement checks proposed actions and observable outcomes; corrective orchestration adapts subsequent instructions and execution strategy. These responsibilities do not mandate separate modules or new infrastructure.

Corrective context shall identify the applicable rule, observed deviation, supporting evidence, permitted corrective actions and conditions for continuation. A focused rule map may omit irrelevant prompt material but shall not remove applicable enforcement or authorize policy changes. Use proportionate, bounded retries; narrow permitted actions, change strategy or model only within delegated authority, and stop with recoverable state when correction cannot be established. Refer unresolved policy conflicts or consequential decisions to the user. Preserve auditable lineage between rules, attempted actions, evidence, corrective instructions and verification outcomes, subject to privacy and knowledge-isolation requirements.

Evaluate existing write guards, verification gates, rule layers, retry mechanisms and lessons before introducing new mechanisms. Specific representations, checks, escalation thresholds and implementation boundaries remain open to evidence-based review and owner authorization.

Preserve sound mechanisms. Refactor, consolidate, complete, or replace mechanisms when the findings justify that decision and the owner approves the scope. Prefer incremental, verifiable changes when practical; do not rule out larger structural corrections when justified. A successful structural review should improve alignment, maintainability and demonstrable functionality, not merely rearrange files.

**Contextual requirements compilation and recoverable scheduling (O):** Apply decisions 001–007 in §§7, 11 and 25 as an integrated architectural direction. Reduce the model's reasoning burden without reducing engineering obligations. Distinguish logical responsibilities for relationship establishment, obligation resolution, contextualization, execution eligibility, verification and recovery; these need not correspond to separate modules. Inspect existing requirements, AST, queue, manifest, model residency, checkpoint and verification mechanisms before proposing additions. Preserve or refine existing aligned behavior. No new infrastructure, feature tickets or sprint changes are authorized by these decisions.

**Verification-centered architecture (O):** Treat deterministic enforcement and outcome verification as complementary responsibilities. Inspect existing mechanisms before adding new ones. Evaluate whether context assembly, execution controls, tests and corrective orchestration reduce avoidable model reasoning while preserving meaningful evidence of correctness. When evaluating the effectiveness of the harness, prefer comparable tasks on the same model and hardware where practical. Assess verified outcomes, regressions, required human intervention, recovery, time and resource expenditure; distinguish inference used for planning, implementation, verification and correction when such measurements are available. These are evaluation criteria, not a requirement to introduce new telemetry, a fixed verification quota or an additional sprint. No architectural change is authorized by this principle alone.

**Empirical evaluation of engineering effectiveness (O):** Significant architectural mechanisms shall have identifiable intended benefits and proportionate evaluation criteria. Evaluate the harness's contribution to engineering quality, autonomy and resource efficiency using representative workloads. Where practical, compare equivalent tasks, model configurations, hardware, starting states, acceptance criteria and resource constraints with and without the mechanism or harness under investigation. Account for nondeterministic model behavior and limitations of the comparison. Assess verified requirements, undetected defects using independent outcome checks, regressions, human intervention, recovery, elapsed time, inference usage, peak memory and energy expenditure where measurable. Consider the cost of deterministic operations as well as inference. Do not infer effectiveness from feature count, token reductions or passing checks alone.

Retain, refine or recommend simplifying mechanisms in light of their demonstrated benefits, tradeoffs and maintenance costs. Treat untested benefits as hypotheses and document uncertainty. Evaluation shall be proportionate to the significance of a decision and available resources. This principle neither requires a dedicated benchmark subsystem or external telemetry nor authorizes expanding the current sprint.

## 28. Open decisions and investigation questions (?)

| Topic | Question to resolve during review |
| --- | --- |
| Owner approval | Which remaining historical-synthesis requirements in v0.4 should be ratified, revised, deferred, or rejected? |
| Memory and knowledge | What is stored, retrieved, compacted and injected today? Are scopes, precedence, and authoritative requirements preserved? Can the current architecture support opt-in private memory, downloadable skills and anonymized general lessons, or is a complete rework justified? |
| Import and continuity | Does import actually establish usable project context, baseline, and safe maintenance behavior? |
| First-run experience | Does a clean installation initialize appropriately, and how are missing prerequisites surfaced? |
| Model orchestration | Which roles and providers are supported? Can concurrent small and large models maintain seamless conversation during production when resources permit? How are capabilities, context and hardware limitations handled? |
| Hardware protection | Do between-call thermal checks and the owner-reported Linux mid-stream pause actually limit computation? What are the platform, engine, sensor, threshold, concurrency and safe-resumption constraints? |
| Autonomy and permissions | How are build approval, network access, tool calls, installation, execution and publication distinguished and enforced? |
| Safety and containment | Which host resources are reachable by model-generated, imported or tool-executed code? What constitutes an adequate execution boundary? |
| Testing and visual QA | Are outcome expectations enforced, and are real applications, integrations and platforms verified? |
| Accessibility | Is accessibility introduced and verified across planning, implementation and actual product interaction? |
| Repository-based collaboration | How can independent local contributors share GitHub project state and an assigned Markdown/CSV tracker while reconciling simultaneous claims and edits? Avoid custom distributed computation. |
| Optional contribution accounting | Is a per-project opt-in tally useful, fair enough, and privacy-preserving? How could manual and AI-assisted contributions be represented without inferring ownership or compensation? |
| Release and security policy | Which unresolved findings prevent delivery or require explicit acknowledgement? How is scope expansion authorized? |
| Dependencies and packaging | Which ecosystems are genuinely supported? Can users choose independent or authorized automatic installation, receive instructions before uploaded batches start, and use deliverables without unnecessary manual setup? |
| Observability and recovery | Are state transitions verified, status accurate, budgets honored, and restoration safe for human work and non-Git data? |
| Creative tools and assets | Which integrations and asset operations are implemented, and how are rights, provenance, preview and quality handled? |
| Architecture | Which historical constraints remain justified, particularly standard-library-only runtime, module responsibilities, prompt pins and coverage gates? Where can solution parsimony reduce unnecessary complexity? |
| Contextual compilation and scheduling | How can existing representations support stable requirement identity, relationship evidence and authority, mandatory context preservation, recoverable batch artifacts, selective invalidation, eligibility and evidence-reconciled recovery? Which schema, checkpoint granularity and residency strategy are justified by measured behavior? |
| Other historical ideas | Voice input/readback, localization breadth, desktop wrapper and remaining unreviewed prompts should be revisited when relevant before becoming baseline requirements. |

## 29. Requirements-to-implementation review method

Begin each architectural investigation with read-only reconnaissance before authorizing its implementation work. Map actual modules, responsibilities, interfaces, data flows, state ownership, boundaries, and tests. Trace representative operations through the code before proposing changes.

For each requirement or capability, record the relevant section above, the implementation evidence (file, function, call path, relevant test), verification evidence or limitations, and a finding:

| Finding | Proposed response |
| --- | --- |
| Aligned and demonstrated | Preserve. |
| Aligned but incomplete | Propose the missing behavior. |
| Aligned but structurally problematic | Consider justified refactoring. |
| Operational but misaligned | Propose a behavior correction. |
| Duplicated or overlapping | Evaluate consolidation. |
| Obsolete or superseded | Evaluate removal. |
| Required but absent | Design the capability. |
| Insufficient evidence | Investigate or establish a representative test. |

No finding automatically authorizes edits. Separate defects, new capabilities, structural changes and design decisions. Build a dependency-aware roadmap only after review, prioritizing safety, reliable operation, and actual utility over feature count.

Maintain three distinct records: this Design & Direction document (intended behavior), a separate Implementation Assessment (observed implementation, supporting evidence, alignment and unresolved questions), and a Development Roadmap (approved, dependency-aware work). The eventual product vision does not define the minimum scope of the first dependable release. Determine priorities from the assessment and owner decisions, not from feature count.

Maintain separate private engineering learning notes as appropriate. Public design, assessment, roadmap and process records provide the project-level evidence and decisions necessary for contributors.

## 30. Design decision history and change control

| Version | Status | Scope |
| --- | --- | --- |
| 0.1 | Original working draft | Mission, engineering principles, adaptive autonomy, continuity, import and maintenance. |
| 0.2 | Expanded working draft | First-run operation, scope preservation, traceability, GUI verification, hardening, knowledge boundaries, and initial acceptance scenarios; later appended external integration, collaborative engineering, user profiles and accessibility by design. |
| 0.3 | Proposed consolidated baseline | Reorganized expanded v0.2 and incorporated findings from 24 reviewed historical prompts. Distinguished owner direction from historical synthesis and open decisions. Added model and resource orchestration, environments, authorized batch execution, distributed collaboration, creative assets, granular permissions, release, recovery, and an evidence-based architecture review method. |
| 0.4 | Revised proposed baseline | Added explicit local-memory assurances, dependency-installation choice and preflight, externally prepared specifications, conditional concurrent models, thermal protection, and solution parsimony. Corrected repository-based collaboration scope and recorded the rejected peer-to-peer compute proposal. Clarified downloadable skills and required anonymized general engineering learning. Kept contribution accounting optional and knowledge-subsystem redesign open. |
| 0.5 | Foundational principle refinement | Added owner-approved inclusivity and accessibility to the process of creation itself in §1; retained existing accessibility obligations and implementation scope. |
| 0.6 | Economic accessibility | Added owner-approved financial and computational accessibility principle in §1; no change to implementation scope or minimum hardware commitments. |
| 0.7 | Single Responsibility Principle | Added owner-approved SRP and proportionate enforcement in §3; no feature expansion or repository authorization. |
| 0.8 | Developer comprehensibility and user authority | Added §§3, 5 and 27 requirements and clarified §9 protection controls; no feature expansion or repository authorization. |
| 0.9 | Responsibility boundary verification | Added owner-directed boundary verification in §§3 and 16; no feature expansion or repository authorization. |
| 0.10 | Verification validity | Strengthened §§3 and 16 with test-double limitations, contrasting inputs, false-positive resistance and defect-sensitive regression evidence; no feature expansion or repository authorization. |
| 0.11 | Closed-loop policy enforcement | Added enforcement over instruction, behavioral checks, adaptive corrective context and auditable escalation in §§3, 16 and 27; no feature expansion or repository authorization. |
| 0.12 | Contextual requirements compilation and recoverable scheduling | Incorporated owner-approved decisions 001–007 in §§7, 11, 16, 25, 27 and 28; no repository or sprint authorization. |
| 0.13 | Validation authority and verification precision | Added four owner-approved refinements in §§3, 11, 16 and 27: centralized knowledge and distributed enforcement, failure containment, semantic invariants and fixture/evidence precision. No feature expansion or repository or sprint authorization. |
| 0.14 | Verification-first engineering and inference allocation | Added owner-directed principles in §§3, 8, 9, 16 and 27: prioritize verified outcomes, distinguish mechanical enforcement from functional assurance, focus inference on unresolved engineering work, and evaluate resource use without fixed token quotas. No feature expansion or repository or sprint authorization. |
| 0.15 | Verification integrity, authority, completion and empirical assurance | Added seven owner-approved refinements: verification independence, evidence validity and selective reverification, instruction authority, transactional completion, empirical evaluation, explicit requirement/decision/hypothesis distinctions and capability-aware execution as a supporting safeguard. No feature expansion or repository or sprint authorization. |

Changes to established requirements shall be deliberate and identifiable, with significant changes accompanied by their rationale. New historical-synthesis proposals remain provisional until ratified by the project owner. Discrepancies between design and implementation shall be investigated rather than silently resolved by rewriting either one.

The existing roadmap is a record of authorized development work, not a substitute for this baseline. T100 Linux CI verification and completion bookkeeping were subsequently recorded as complete (commit `8180dfd`, owner-reported). Neither this document nor architectural reconnaissance independently authorizes repository changes or changes to the sprint.

---

## Appendix — Historical design evidence

The following source prompts were reviewed across three batches. Filenames are retained to support later reconnaissance; the prompts are not approved tickets, evidence of completion, or mandatory module-level instructions.

| Source family | Historical prompt filenames (prefix `beard_harness_`, suffix `_prompt.txt`) |
| --- | --- |
| Knowledge, profiles, efficiency | `ast_graph_and_user_memory`; `context_compaction_and_loop_guard`; `skills_folder`; `user_profile_and_auto_stack`; `model_picker_and_implementer_read` |
| Collaboration and execution | `distributed_team_collab`; `verified_handoff_and_autostart`; `inline_autobuild_and_batch`; `pair_programmer`; `run_checkpoints_and_ticket_budgets` |
| Quality and safety | `user_intent_outcome_tests`; `ethical_safety_guard`; `one_click_release_audit`; `auto_visual_look_gate`; `concise_discovery_and_privacy_defaults` |
| Integration, dependencies and delivery | `oneliner_export_and_publish`; `managed_project_deps`; `unreal_mcp_bridge`; `web_access_modes` |
| Creative production and user experience | `audio_packaging_preview`; `game_art_and_logos`; `pro_onboarding_and_recovery`; `interactive_ui_spotlight_tour`; `live_build_narration` |

These 24 prompts represent selected historical evidence, not the entire set of saved development prompts. Their implementation and completion status have not been established by this document.

**Superseded historical evidence:** The owner identified the distributed team collaboration prompt as an unvetted AI-generated future prompt that exceeded their scope. Its peer-to-peer compute/workload-distribution proposal is explicitly rejected; §14 is the controlling direction. Historical suggestions about memory, skills and context mechanisms likewise do not override the clarified §6 and §24 requirements.
