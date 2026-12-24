from discord_bot.cogs.owner_clone_jobs import OwnerCloneJobs
from modules import owner_clone_jobs as jobs


def test_web_waits_longer_than_the_clone_polls():
    assert OwnerCloneJobs._loop.seconds < jobs.WAIT_SECONDS < jobs.FRESH_SECONDS
