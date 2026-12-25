"""The turn graph: which node runs after which. Nodes are in intake, safety, coaching and reply; nothing here does work.

    print(diagram())      # the Mermaid picture in docs/LANGGRAPH_MIGRATION.md is this output
"""
from __future__ import annotations

from functools import lru_cache

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langsmith.run_helpers import tracing_context

from . import coaching, intake, reply, safety
from .state import TurnContext, TurnInput, TurnOutput, TurnState


# ------------------------------------------------------------------------------------- routing
def after_save(state: TurnState) -> str:
    if state["msg_id"] is None:
        return "replay_reply"
    return "decide_route" if state["l0"].tier == "A" else "gather_context"


def understand(state: TurnState, runtime: Runtime[TurnContext]) -> list[str]:
    """What runs in parallel for this message."""
    c, session = runtime.context, state["session"]
    nodes = ["analyze", "embed_message"]
    if c.pipe._nemo_for(c.profile).enabled:
        nodes.append("nemo_input")
    if session.prev_session_id and session.prev_summary_status in ("pending", None):
        nodes.append("summarise_previous")
    return nodes


def after_policy(state: TurnState) -> str:
    return "save_facts" if state["decision"].route == "coaching" else "template_reply"


def after_prompt(state: TurnState) -> str:
    return "outage_reply" if state.get("failure") else "compose"


def after_compose(state: TurnState) -> str:
    return "outage_reply" if state.get("failure") else "check_output"


def after_output(state: TurnState) -> str:
    return "blocked_reply" if state["violation"] else "render_reply"


# ------------------------------------------------------------------------------------- wiring
@lru_cache(maxsize=1)
def turn_graph() -> CompiledStateGraph:
    """Compiled once per process. It holds no user data, so every pipeline and every turn shares it."""
    g = StateGraph(TurnState, context_schema=TurnContext, input_schema=TurnInput, output_schema=TurnOutput)
    for node in (intake.open_turn, intake.check_regex, intake.save_message, intake.replay_reply,
                 intake.gather_context, intake.summarise_previous,
                 safety.analyze, safety.embed_message, safety.nemo_input, safety.decide_route,
                 coaching.save_facts, coaching.search_documents, coaching.recall_chats, coaching.build_prompt,
                 coaching.compose,
                 reply.check_output, reply.render_reply, reply.blocked_reply, reply.outage_reply,
                 reply.template_reply, reply.save_reply):
        g.add_node(node.__name__, node)

    g.add_edge(START, "open_turn")
    g.add_edge("open_turn", "check_regex")
    g.add_edge("check_regex", "save_message")
    g.add_conditional_edges("save_message", after_save, ["replay_reply", "decide_route", "gather_context"])
    g.add_edge("replay_reply", END)

    parallel = ["analyze", "embed_message", "nemo_input", "summarise_previous"]
    g.add_conditional_edges("gather_context", understand, parallel)
    for name in parallel:
        g.add_edge(name, "decide_route")
    g.add_conditional_edges("decide_route", after_policy, ["save_facts", "template_reply"])

    for name in ("search_documents", "recall_chats"):
        g.add_edge("save_facts", name)
        g.add_edge(name, "build_prompt")
    g.add_conditional_edges("build_prompt", after_prompt, ["compose", "outage_reply"])
    g.add_conditional_edges("compose", after_compose, ["check_output", "outage_reply"])
    g.add_conditional_edges("check_output", after_output, ["render_reply", "blocked_reply"])

    for name in ("render_reply", "blocked_reply", "outage_reply", "template_reply"):
        g.add_edge(name, "save_reply")
    g.add_edge("save_reply", END)
    return g.compile(name="ba_turn")


def run_turn(text: str, ctx: TurnContext) -> TurnOutput:
    """One message through the graph. LangSmith tracing is forced off, whatever the environment says: a trace would
    send the user's words to an outside service."""
    config = {} if ctx.pipe.db_path else {"max_concurrency": 1}     # one shared in-memory connection: no parallel nodes
    with tracing_context(enabled=False):
        return turn_graph().invoke({"text": text}, config=config, context=ctx)


def diagram() -> str:
    return turn_graph().get_graph().draw_mermaid()
