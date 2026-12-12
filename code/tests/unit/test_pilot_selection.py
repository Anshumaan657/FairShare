from evaluation.pilot_selection import select_pilots


def test_dynamic_pilot_selects_four_slot_cases_and_varied_objectives():
    requests = []
    for index in range(12):
        slot = index < 6
        objective = "cost_per_outcome" if slot else ["net_value", "max_confirmed_outcomes", "cost_per_outcome"][index % 3]
        question = ("Design an A/B test slot requiring at least $20 per arm and inspect the video creative."
                    if slot else "Inspect the image and compare the campaign creative.")
        requests.append({"case_id": f"request_{index}", "campaign_id": f"campaign_{index}",
                         "objective": objective, "question": question})
    selected = select_pilots(requests)
    assert len(selected["two"]) == 2
    assert len(selected["ten"]) == 10
    assert sum(item["slot_requirement"] for item in selected["ten"]) == 4
    assert {item["objective"] for item in selected["ten"]} == {
        "cost_per_outcome", "net_value", "max_confirmed_outcomes",
    }
