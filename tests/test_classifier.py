from subguard.classifier import classify_service


def test_classifies_streaming_service_as_tier_two_only():
    result = classify_service(
        title="sooka subscription plans",
        page_text="Watch sports, TV shows, movies and live sports through streaming.",
    )

    assert result.categories == ("digital_entertainment",)
    assert result.tier1_applicable is False
    assert result.applicable_tiers == ("tier-2",)
    assert result.needs_manual_review is False


def test_classifies_prescribed_fitness_service_into_both_tiers():
    result = classify_service(
        title="Fitness club membership",
        page_text="Gym and personal trainer subscription plans.",
    )

    assert result.categories == ("fitness_health",)
    assert result.tier1_applicable is True
    assert result.applicable_tiers == ("tier-1", "tier-2")
    assert result.needs_manual_review is False


def test_unknown_service_is_sent_for_manual_tier_review():
    result = classify_service(
        title="Example subscription",
        page_text="A recurring service with no category description.",
    )

    assert result.categories == ("unclassified",)
    assert result.tier1_applicable is None
    assert result.needs_manual_review is True


def test_water_purifier_rental_is_tier_one_water_filtration():
    result = classify_service(
        title="Coway Villaem water purifier",
        page_text="Rent this water purifier with a monthly rental package.",
    )

    assert result.categories == ("water_filtration",)
    assert result.tier1_applicable is True
    assert result.applicable_tiers == ("tier-1", "tier-2")
