# Security

Please report security problems privately and not in a public issue: open the [Security tab](https://github.com/yunustopalogullari-sudo/de-site-launch/security) of this repository and choose **Report a vulnerability**.

Helpful details are the version (`python3 site_check.py --version`), the command you ran and a minimal page or server response that shows the problem.

Of particular interest, because the tool reads pages it does not control:

- reading files outside the folder that is being checked
- requests to hosts other than the one named, without `--browser`
- page content that reaches the terminal or the report in a harmful form

Only the latest version is maintained.

Wrong or outdated legal rules are not security problems. Please use a normal issue for those.
