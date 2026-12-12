"""Exact money arithmetic: Decimal only, explicit rounding, allocations that never lose or invent a cent."""

from decimal import Decimal

import pytest

from apfi.money import (
    MoneyError,
    allocate_by_shares,
    allocate_proportional,
    format_amount,
    from_cents,
    parse_money_text,
    quantize_cents,
    require_cents,
    sum_money,
    to_cents,
    to_decimal,
)

D = Decimal


class TestToDecimal:
    def test_accepts_exact_types(self):
        assert to_decimal("4821.37") == D("4821.37")
        assert to_decimal(42) == D("42")
        assert to_decimal(D("-0.5")) == D("-0.5")

    def test_rejects_float_by_default(self):
        with pytest.raises(MoneyError):
            to_decimal(4821.37)

    def test_float_opt_in_uses_shortest_repr(self):
        # Spreadsheet cells: 4821.37 must not become 4821.36999999999989086...
        assert to_decimal(4821.37, allow_float=True) == D("4821.37")
        assert to_decimal(0.35, allow_float=True) == D("0.35")

    @pytest.mark.parametrize("bad", [True, "1e3", "12,34", "abc", "", None, float("nan")])
    def test_rejects_non_plain_values(self, bad):
        with pytest.raises(MoneyError):
            to_decimal(bad, allow_float=True)


class TestParseMoneyText:
    @pytest.mark.parametrize(
        "text, expected",
        [
            ("$18,204.53", D("18204.53")),
            ("18204.53", D("18204.53")),
            ("$0.00", D("0.00")),
            ("($1,480.00)", D("-1480.00")),
            ("-$1,480.00", D("-1480.00")),
            ("  $2,345,678.91 ", D("2345678.91")),
        ],
    )
    def test_valid_formats(self, text, expected):
        assert parse_money_text(text) == expected

    @pytest.mark.parametrize("bad", ["1,00.00", "($1,480.00", "--5", "-($5)", "$", "12.3.4", "USD"])
    def test_invalid_formats(self, bad):
        with pytest.raises(MoneyError):
            parse_money_text(bad)


class TestRounding:
    def test_half_up_to_cents(self):
        assert quantize_cents(D("3318.4875")) == D("3318.49")
        assert quantize_cents(D("612.0625")) == D("612.06")
        assert quantize_cents(D("2.005")) == D("2.01")
        assert quantize_cents(D("-2.005")) == D("-2.01")   # symmetric for credits

    def test_require_cents_rejects_sub_cent(self):
        with pytest.raises(MoneyError):
            require_cents(D("1.234"))
        assert require_cents(D("5")) == D("5.00")

    def test_sum_money_rejects_floats(self):
        with pytest.raises(MoneyError):
            sum_money([D("1.00"), 2.0])
        assert sum_money([D("0.10"), D("0.20")]) == D("0.30")


class TestAllocateByShares:
    SHARES = {"OPS": D("0.40"), "LAB": D("0.35"), "ADM": D("0.25")}

    def test_exact_split(self):
        assert allocate_by_shares(D("100.00"), self.SHARES, "OPS") == {
            "OPS": D("40.00"), "LAB": D("35.00"), "ADM": D("25.00"),
        }

    def test_rounding_difference_goes_to_remainder_key(self):
        parts = allocate_by_shares(D("10.01"), self.SHARES, "OPS")
        assert parts == {"OPS": D("4.01"), "LAB": D("3.50"), "ADM": D("2.50")}
        assert sum(parts.values()) == D("10.01")

    def test_tiny_total_never_loses_a_cent(self):
        parts = allocate_by_shares(D("0.03"), self.SHARES, "OPS")
        assert sum(parts.values()) == D("0.03")

    def test_negative_total_for_credits(self):
        parts = allocate_by_shares(D("-10.01"), self.SHARES, "OPS")
        assert parts == {"OPS": D("-4.01"), "LAB": D("-3.50"), "ADM": D("-2.50")}

    def test_shares_must_sum_to_one(self):
        with pytest.raises(MoneyError):
            allocate_by_shares(D("1.00"), {"OPS": D("0.5"), "LAB": D("0.4")}, "OPS")

    def test_remainder_key_must_exist(self):
        with pytest.raises(MoneyError):
            allocate_by_shares(D("1.00"), self.SHARES, "XYZ")

    def test_total_must_be_cents(self):
        with pytest.raises(MoneyError):
            allocate_by_shares(D("1.005"), self.SHARES, "OPS")


class TestAllocateProportional:
    def test_difference_goes_to_largest_line(self):
        # 1/6 -> 0.17, 1/6 -> 0.17, 4/6 -> 0.67 sums to 1.01; the -0.01 lands on the largest line.
        assert allocate_proportional(D("1.00"), [D("1"), D("1"), D("4")]) == [
            D("0.17"), D("0.17"), D("0.66"),
        ]

    def test_tie_goes_to_first_largest_line(self):
        assert allocate_proportional(D("0.10"), [D("1"), D("1"), D("1")]) == [
            D("0.04"), D("0.03"), D("0.03"),
        ]

    def test_exact_split_has_no_adjustment(self):
        assert allocate_proportional(D("84.00"), [D("1500.00"), D("600.00")]) == [
            D("60.00"), D("24.00"),
        ]

    def test_parts_always_sum_to_total(self):
        weights = [D("13.37"), D("1.01"), D("99.99"), D("0.50")]
        assert sum(allocate_proportional(D("8.23"), weights)) == D("8.23")

    @pytest.mark.parametrize("weights", [[], [D("0"), D("0")], [D("1"), D("-1")]])
    def test_invalid_weights(self, weights):
        with pytest.raises(MoneyError):
            allocate_proportional(D("1.00"), weights)


def test_format_amount():
    assert format_amount(D("-1480")) == "-1480.00"
    assert format_amount(D("18204.53")) == "18204.53"
    assert format_amount(D("1E+3")) == "1000.00"


# --- New in this project: integer cents for SQLite storage (no original test) ---------------------------


class TestCents:
    @pytest.mark.parametrize("amount, cents", [(D("1721.52"), 172152), (D("-140.40"), -14040), (D("0"), 0),
                                               (D("5"), 500), (D("0.01"), 1)])
    def test_round_trip_is_exact(self, amount, cents):
        assert to_cents(amount) == cents
        assert from_cents(cents) == amount.quantize(D("0.01"))

    def test_sub_cent_amounts_are_refused_not_rounded(self):
        with pytest.raises(MoneyError):
            to_cents(D("1.005"))

    @pytest.mark.parametrize("bad", [1.5, True, "100", D("100")])
    def test_from_cents_accepts_only_int(self, bad):
        with pytest.raises(MoneyError):
            from_cents(bad)
