# Contributing

Bug reports, corrections and support for more services are welcome. For a large change, open an issue first.

## Report a problem

1. Run the command again with `--json`.
2. Copy the result, the version of Python and your system into an issue.
3. Remove private data first. Never paste the output of `orca account list`, because it contains emails and account IDs. Never paste an API key.

To add a service, tell us how a program can read its quota. [The quota types page](docs/QUOTA_TYPES.md) explains the types. You can connect most services yourself with [your own program](README.md#use-your-own-program-without-orca).

## Change the code

1. Read [the repository instructions](AGENTS.md). Modelier has no dependencies, and it supports Python 3.9.
2. Use fictional models, accounts and readings in examples and tests.
3. Add a test for each change of behavior. Then run all tests:

   ```sh
   PYTHONPATH=src python3 -m unittest discover -s tests
   ```

4. For the Orca plugin, also run `orca plugin check plugins/orca`.
5. Open a pull request. Say what changes for the user.

Your contribution uses the [MIT License](LICENSE).
