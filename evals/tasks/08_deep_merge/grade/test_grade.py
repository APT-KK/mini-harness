import copy
from merge import deep_merge

def test_nested_levels():
    base = {"a": {"b": {"c": 1, "d": 2}}, "k": 1}
    over = {"a": {"b": {"d": 3, "e": 4}}, "z": 9}
    assert deep_merge(base, over) == {"a": {"b": {"c": 1, "d": 3, "e": 4}}, "k": 1, "z": 9}

def test_non_dict_replaces():
    assert deep_merge({"a": {"x": 1}}, {"a": 5}) == {"a": 5}
    assert deep_merge({"a": 5}, {"a": {"x": 1}}) == {"a": {"x": 1}}

def test_no_mutation():
    base = {"a": {"b": 1}}
    over = {"a": {"c": 2}}
    b0, o0 = copy.deepcopy(base), copy.deepcopy(over)
    out = deep_merge(base, over)
    out["a"]["new"] = 1
    assert base == b0 and over == o0
