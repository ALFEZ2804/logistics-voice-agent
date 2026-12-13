"""Decisiones simuladas para probar la aplicación sin volver a clasificar frases."""

from ops_agent.document_intent import ClassifyTurn, TurnContext, TurnIntent


def intents(*sequence: TurnIntent) -> ClassifyTurn:
    pending = iter(sequence)

    async def classify(_turn: TurnContext) -> TurnIntent:
        return next(pending)

    return classify
