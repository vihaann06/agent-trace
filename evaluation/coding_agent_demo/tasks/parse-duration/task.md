# Implement parse_duration

Implement `parse_duration` in the `timeparse` package. It takes strings like "1h30m", "2h", "45s"
or "1h2m3s" (hours, minutes and seconds, each optional but always in that order, each a whole
number) and returns the total number of seconds as an int. Any other input, including an empty
string, must raise ValueError. Make the existing tests pass and add tests for the cases you handle.
