

def test_likely_results_count_a_repeated_number():
    from fractions import Fraction
    from app.services import guardrails
    assert Fraction(2) in guardrails.likely_results("what is 1 + 1?")
    assert Fraction(9) in guardrails.likely_results("3 x 3")
    assert guardrails.leaks_result("1 + 1 is 2.", "what is 1 + 1?")
