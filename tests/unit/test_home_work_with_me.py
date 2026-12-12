"""Homepage "Work with me" section: invest / hire / buy the source code / other, by email to the developer, no invented prices."""
import re
from pathlib import Path

HOME = Path("website/index.html").read_text(encoding="utf-8")
SEC = HOME.split('<section id="work-with-me">')[1].split("</section>")[0]
CFG = Path("website/assets/config.js").read_text(encoding="utf-8")


def test_section_is_on_the_homepage_before_security_and_linked_from_the_footer():
    assert HOME.index('id="work-with-me"') < HOME.index('id="security"')
    assert 'href="/#work-with-me"' in HOME


def test_all_four_options_email_the_developer_with_a_subject():
    email = re.search(r'CONTACT_EMAIL: "([^"]+)"', CFG).group(1)
    for label, subject in (("Email about investing", "Investing"), ("Hire me", "Work"), ("Ask about the code", "source%20code"), ("Get in touch", "enquiry")):
        m = re.search(r'<a class="btn primary" href="mailto:([^?"]+)\?subject=([^"]*)">' + re.escape(label), SEC)
        assert m and m.group(1) == email and subject in m.group(2), label


def test_discord_and_other_links_and_no_invented_terms():
    assert 'data-support href="https://discord.gg/DYfajXrP9B"' in SEC and 'href="/build-your-own-bot/"' in SEC and 'href="/support/"' in SEC
    assert "$" not in SEC and "%" not in SEC.replace("%20", "")           # no prices or percentages promised
    assert "No prices or terms are set until we" in SEC


def test_markup_is_safe_and_matches_the_site_pattern():
    assert "<script" not in SEC and "style=" not in SEC and "onclick" not in SEC
    assert SEC.count('class="card hover reveal"') == 4 and 'class="grid g4"' in SEC
