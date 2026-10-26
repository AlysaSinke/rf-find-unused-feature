from test.atest.utils import AcceptanceTest


class TestCommandAcceptance(AcceptanceTest):
    def test_variables_command_reports_every_duplicate_definition(self):
        """Every unused definition is reported, even when the same name is reused."""
        self.run_test(
            ["variables", "./robot_test_data"],
            "./expected_output.log",
            __file__,
            expected_exit_code=2,
        )
