"""In-memory FlowFactsPort fake."""

from datetime import date

from domain.money_flow import FlowFacts


class FakeFlowFacts:
    def __init__(self, facts: dict[str, FlowFacts]) -> None:
        self._facts = facts

    def flow_facts(self, ticker: str, as_of: date) -> FlowFacts:
        return self._facts.get(ticker, FlowFacts(ticker=ticker, facts_as_of=as_of))
