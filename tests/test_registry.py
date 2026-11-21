import datetime
from unittest.mock import Mock

import pytest
import rdflib

from lean_fdp_index import registry
from lean_fdp_index.qc import QcReport, Verdict

NOW = datetime.datetime(2026, 10, 23, 12, 0, 0)


def test_entry_to_graph_includes_core_fields():
    entry = registry.RegistryEntry(
        uri="https://example.org/catalog/1",
        url="https://example.org/dump.ttl",
        status="accepted_with_warning",
        consecutive_failures=1,
        last_checked=NOW,
        last_success=NOW,
        warnings=["DataService x is dead"],
    )

    g = registry.entry_to_graph(entry)

    subj = next(iter(g.subjects()))
    assert str(subj) == entry.uri
    assert (subj, registry.LEAN.registeredUrl, None) in g
    assert (subj, registry.LEAN.status, None) in g
    assert len(list(g.objects(subj, registry.LEAN.warning))) == 1


def test_entry_to_graph_includes_title_when_set():
    entry = registry.RegistryEntry(uri="https://example.org/1", url="https://example.org/1.ttl", title="My FDP")

    g = registry.entry_to_graph(entry)

    subj = next(iter(g.subjects()))
    assert (subj, registry.LEAN.title, None) in g


def test_entry_to_graph_omits_title_when_unset():
    entry = registry.RegistryEntry(uri="https://example.org/1", url="https://example.org/1.ttl")

    g = registry.entry_to_graph(entry)

    subj = next(iter(g.subjects()))
    assert not list(g.objects(subj, registry.LEAN.title))


def test_entry_to_graph_includes_description_when_set():
    entry = registry.RegistryEntry(
        uri="https://example.org/1", url="https://example.org/1.ttl", description="A test FDP."
    )

    g = registry.entry_to_graph(entry)

    subj = next(iter(g.subjects()))
    assert (subj, registry.LEAN.description, rdflib.Literal("A test FDP.")) in g


def test_entry_to_graph_omits_description_when_unset():
    entry = registry.RegistryEntry(uri="https://example.org/1", url="https://example.org/1.ttl")

    g = registry.entry_to_graph(entry)

    subj = next(iter(g.subjects()))
    assert not list(g.objects(subj, registry.LEAN.description))


def test_entry_to_graph_includes_resource_type_when_set():
    entry = registry.RegistryEntry(
        uri="https://example.org/1", url="https://example.org/1.ttl", resource_type="Dataset"
    )

    g = registry.entry_to_graph(entry)

    subj = next(iter(g.subjects()))
    assert (subj, registry.LEAN.resourceType, rdflib.Literal("Dataset")) in g


def test_entry_to_graph_omits_unset_timestamps():
    entry = registry.RegistryEntry(uri="https://example.org/1", url="https://example.org/1.ttl")

    g = registry.entry_to_graph(entry)

    subj = next(iter(g.subjects()))
    assert not list(g.objects(subj, registry.LEAN.lastChecked))
    assert not list(g.objects(subj, registry.LEAN.lastSuccess))


def test_upsert_entry_scopes_delete_and_insert_to_registry_graph():
    store = Mock()
    entry = registry.RegistryEntry(uri="https://example.org/catalog/1", url="https://example.org/1.ttl")

    registry.upsert_entry(store, entry)

    store.sparql_update.assert_called_once()
    update = store.sparql_update.call_args.args[0]
    assert registry.REGISTRY_GRAPH in update
    assert "DELETE WHERE" in update
    assert "INSERT DATA" in update
    assert "https://example.org/catalog/1" in update


def test_remove_entry_deletes_only_that_subject():
    store = Mock()

    registry.remove_entry(store, "https://example.org/catalog/1")

    update = store.sparql_update.call_args.args[0]
    assert "<https://example.org/catalog/1> ?p ?o" in update
    assert registry.REGISTRY_GRAPH in update


def _sparql_results(rows):
    return {"results": {"bindings": rows}}


def _binding(**kv):
    return {k: {"value": v} for k, v in kv.items()}


def test_get_entry_returns_none_when_not_registered():
    store = Mock()
    store.sparql_select.return_value = _sparql_results([])

    assert registry.get_entry(store, "https://example.org/missing") is None


def test_get_entry_reconstructs_all_fields():
    store = Mock()
    store.sparql_select.return_value = _sparql_results([
        _binding(p=str(registry.LEAN.registeredUrl), o="https://example.org/1.ttl"),
        _binding(p=str(registry.LEAN.title), o="Example Catalog"),
        _binding(p=str(registry.LEAN.resourceType), o="Catalog"),
        _binding(p=str(registry.LEAN.description), o="A catalog of example data."),
        _binding(p=str(registry.LEAN.status), o="accepted_with_warning"),
        _binding(p=str(registry.LEAN.consecutiveFailures), o="2"),
        _binding(p=str(registry.LEAN.lastChecked), o=NOW.isoformat()),
        _binding(p=str(registry.LEAN.lastSuccess), o=NOW.isoformat()),
        _binding(p=str(registry.LEAN.warning), o="DataService x is dead"),
    ])

    entry = registry.get_entry(store, "https://example.org/catalog/1")

    assert entry.uri == "https://example.org/catalog/1"
    assert entry.url == "https://example.org/1.ttl"
    assert entry.title == "Example Catalog"
    assert entry.resource_type == "Catalog"
    assert entry.description == "A catalog of example data."
    assert entry.status == "accepted_with_warning"
    assert entry.consecutive_failures == 2
    assert entry.last_checked == NOW
    assert entry.last_success == NOW
    assert entry.warnings == ["DataService x is dead"]


def test_list_entries_queries_sorted_subjects_then_fetches_each(mocker):
    store = Mock()
    store.sparql_select.return_value = _sparql_results([
        _binding(uri="https://example.org/1"),
        _binding(uri="https://example.org/2"),
    ])
    mocker.patch(
        "lean_fdp_index.registry.get_entry",
        side_effect=lambda s, u: registry.RegistryEntry(uri=u, url=u + ".ttl"),
    )

    entries = registry.list_entries(store)

    assert [e.uri for e in entries] == ["https://example.org/1", "https://example.org/2"]
    query = store.sparql_select.call_args.args[0]
    assert "ORDER BY ?sortkey" in query
    assert "LIMIT" not in query
    assert "OFFSET 0" in query


def test_list_entries_applies_limit_and_offset_to_the_sparql_query(mocker):
    store = Mock()
    store.sparql_select.return_value = _sparql_results([])
    mocker.patch("lean_fdp_index.registry.get_entry")

    registry.list_entries(store, limit=25, offset=50)

    query = store.sparql_select.call_args.args[0]
    assert "LIMIT 25" in query
    assert "OFFSET 50" in query


def test_list_entries_sort_by_type_uses_type_sortkey(mocker):
    store = Mock()
    store.sparql_select.return_value = _sparql_results([])
    mocker.patch("lean_fdp_index.registry.get_entry")

    registry.list_entries(store, sort="type")

    query = store.sparql_select.call_args.args[0]
    assert "?type" in query
    assert "ORDER BY ?sortkey ?titlekey" in query


def test_list_entries_desc_order_wraps_sortkey_in_desc(mocker):
    store = Mock()
    store.sparql_select.return_value = _sparql_results([])
    mocker.patch("lean_fdp_index.registry.get_entry")

    registry.list_entries(store, order="desc")

    query = store.sparql_select.call_args.args[0]
    assert "ORDER BY DESC(?sortkey) ?titlekey" in query


def test_list_entries_rejects_unknown_sort_key():
    with pytest.raises(ValueError):
        registry.list_entries(Mock(), sort="bogus")


def test_list_entries_rejects_unknown_order():
    with pytest.raises(ValueError):
        registry.list_entries(Mock(), order="bogus")


def test_count_entries_reads_count_binding():
    store = Mock()
    store.sparql_select.return_value = _sparql_results([_binding(count="42")])

    assert registry.count_entries(store) == 42


def test_count_entries_returns_zero_when_no_binding():
    store = Mock()
    store.sparql_select.return_value = _sparql_results([])

    assert registry.count_entries(store) == 0


def test_list_entries_no_search_clause_by_default(mocker):
    store = Mock()
    store.sparql_select.return_value = _sparql_results([])
    mocker.patch("lean_fdp_index.registry.get_entry")

    registry.list_entries(store)

    query = store.sparql_select.call_args.args[0]
    assert "FILTER" not in query


def test_list_entries_search_matches_title_or_description(mocker):
    store = Mock()
    store.sparql_select.return_value = _sparql_results([])
    mocker.patch("lean_fdp_index.registry.get_entry")

    registry.list_entries(store, q="beacon")

    query = store.sparql_select.call_args.args[0]
    assert 'CONTAINS(LCASE(STR(COALESCE(?title, "")))' in query
    assert 'CONTAINS(LCASE(STR(COALESCE(?description, "")))' in query
    assert 'LCASE("beacon")' in query
    assert "lean:description ?description" in query


def test_list_entries_escapes_search_input(mocker):
    store = Mock()
    store.sparql_select.return_value = _sparql_results([])
    mocker.patch("lean_fdp_index.registry.get_entry")

    registry.list_entries(store, q='a"b\\c')

    query = store.sparql_select.call_args.args[0]
    assert '"a\\"b\\\\c"' in query


def test_count_entries_applies_same_search_filter(mocker):
    store = Mock()
    store.sparql_select.return_value = _sparql_results([_binding(count="3")])

    assert registry.count_entries(store, q="beacon") == 3
    query = store.sparql_select.call_args.args[0]
    assert "FILTER" in query
    assert 'LCASE("beacon")' in query


def test_upsert_on_success_resets_failure_streak_and_upserts(mocker):
    store = Mock()
    mock_upsert = mocker.patch("lean_fdp_index.registry.upsert_entry")
    report = QcReport(verdict=Verdict.ACCEPT_WITH_WARNING, reason="1 dead", warnings=["w"])

    entry = registry.upsert_on_success(
        store,
        "https://example.org/1",
        "https://example.org/1.ttl",
        report,
        NOW,
        title="My Catalog",
        resource_type="Catalog",
        description="A test catalog.",
    )

    assert entry.consecutive_failures == 0
    assert entry.last_success == NOW
    assert entry.status == "accepted_with_warning"
    assert entry.warnings == ["w"]
    assert entry.resource_type == "Catalog"
    assert entry.title == "My Catalog"
    assert entry.description == "A test catalog."
    mock_upsert.assert_called_once_with(store, entry)
