from test.atest.utils import AcceptanceTest


class TestCommandAcceptance(AcceptanceTest):
    def test_variables_command_reports_orphaned_variable_files(self):
        """A yaml variable file that no `Variables` setting ever imports must still be reported."""
        self.run_test(
            ["variables", "./robot_test_data"],
            "./expected_output.log",
            __file__,
            expected_exit_code=1,
        )
