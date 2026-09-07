# test_full_workflow.py
from agents.graph import run_workflow
from observability.tracing import new_correlation_id

result = run_workflow("data/sample_invoices/example_001.png", new_correlation_id())
print("Route:", result["route"])
print("Reason:", result["final_result"]["reason"])
print("Validation valid:", result["validation_result"].is_valid)
print("Match:", result["match_result"].matched, result["match_result"].match_type)
print("Risk level:", result["risk_result"]["risk_level"])