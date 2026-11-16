import unittest
from kinecttrace_examiner.testsupport import self_test

class ExaminerTests(unittest.TestCase):
    def test_end_to_end(self):
        self_test()

if __name__ == '__main__':
    unittest.main()
