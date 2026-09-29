from grades import average, letter_grade

def test_average():
    assert average([]) == 0.0
    assert average([80, 90]) == 85

def test_boundaries():
    assert [letter_grade(s) for s in (90, 89.9, 80, 70, 60, 59)] == ["A", "B", "B", "C", "D", "F"]
    assert letter_grade(100) == "A"
