from modules import bot_builder_pitch as pitch
from discord_bot.cogs import bot_builder_nudge, _views_automod_reminders as rem


def test_pitch_has_the_heading_and_the_price():
    assert pitch.HEADING in pitch.pitch_text() and "$20" in pitch.pitch_text()
    assert pitch.HEADING in pitch.reminder_text()


def test_site_and_faq_links_point_at_the_build_page():
    assert pitch.site_url().endswith("/build-your-own-bot/")
    assert pitch.faq_url().endswith("/build-your-own-bot/#faq")


def test_reminder_view_has_a_build_bot_button():
    labels = []
    def walk(c):
        labels.append(getattr(c, "label", None))
        labels.append(getattr(getattr(c, "item", None), "label", None))
        for ch in getattr(c, "children", []) or []:
            walk(ch)
    walk(bot_builder_nudge.reminder_view())
    assert "Build Bot" in labels


def test_automod_reminder_carries_a_build_bot_button():
    ids = [getattr(c, "custom_id", "") or "" for c in rem.build_reminder_view(1).children]
    assert any(i.startswith("bb:open:") for i in ids)
