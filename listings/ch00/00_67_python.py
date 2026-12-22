import unittest

def refund_amount(charges: list[float], already_refunded: float = 0.0) -> float:
    """Refund every charge after the first, minus anything already refunded."""
    owed = sum(charges[1:]) - already_refunded
    return round(max(owed, 0.0), 2)

class RefundAmountTest(unittest.TestCase):
    def test_duplicate_charge_refunds_one(self):
        self.assertEqual(refund_amount([49.00, 49.00]), 49.00)

    def test_single_charge_refunds_nothing(self):
        self.assertEqual(refund_amount([49.00]), 0.0)

    def test_never_refunds_twice(self):
        self.assertEqual(refund_amount([49.00, 49.00], already_refunded=49.00), 0.0)

if __name__ == "__main__":
    unittest.main()
