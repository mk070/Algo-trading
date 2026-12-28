"""Display-only math; no app, provider, or database access."""
import pytest
from app.lab.paper_target_display import paper_target_display, time_exit_text


@pytest.mark.parametrize("entry,stop,expected", [(81.05,77.54,88.07),(2258.96,2161.62,2453.64),
    (101.25,95.0,113.75)])
def test_reference_target_exact_decimal(entry, stop, expected):
    assert paper_target_display(entry,stop)=={
        "kind":"REFERENCE_2R","price":expected,"fixed_model_target":False}


@pytest.mark.parametrize("entry,stop", [(None,95), (100,None),(0,95),(100,0),(100,100),(100,101),
    (100,-2),(float("nan"),95),(100,float("inf")),(True,0.5),("100",90),(100,"95"),
    (1e308,1.0),(0.001,0.0009)])
def test_bad_or_unrepresentable_reference_never_invents_target(entry,stop):
    assert paper_target_display(entry,stop)=={
        "kind":"UNAVAILABLE","price":None,"fixed_model_target":False}


def test_genuine_modeled_target_when_explicitly_supplied_takes_precedence():
    assert paper_target_display(100,95,modeled_target=130)=={
        "kind":"MODEL_TARGET","price":130.0,"fixed_model_target":True}
    assert paper_target_display(100,95,modeled_target=90)=={
        "kind":"UNAVAILABLE","price":None,"fixed_model_target":None}


def test_exit_text_is_existing_time_or_stop_rule():
    assert time_exit_text(7,95)=="Model exit: stop or time exit (7 sessions)"
    assert time_exit_text(7,None)=="Model exit: time exit (7 sessions)"
    assert time_exit_text(None,95)=="Model exit: stop or time exit"
