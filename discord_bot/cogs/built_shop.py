# path: discord_bot/cogs/built_shop.py

"""/shop: a server admin buys the functions the bot's owner has put on sale. The buyer pays the OWNER directly (Stripe, PayPal or Paystack,
whichever the owner connected). Ships inside every built bot; it only talks to PRIME BOT's shop API through modules/built_shop.py."""
import discord
from discord import app_commands
from discord.ext import commands

from modules import built_shop


def _price(item: dict) -> str:
    return f"{item['price_minor'] / 100:,.2f} {item['currency']}"


class EmailModal(discord.ui.Modal, title="Email for your receipt"):
    email = discord.ui.TextInput(label="Email address", placeholder="you@example.com", max_length=120)

    def __init__(self, on_done):
        super().__init__()
        self.on_done = on_done

    async def on_submit(self, interaction: discord.Interaction):
        await self.on_done(interaction, str(self.email.value).strip())


class ShopView(discord.ui.View):
    def __init__(self, user_id: int, guild_id: int, items: list, owned: list, providers: list):
        super().__init__(timeout=900)
        self.user_id, self.guild_id, self.providers = user_id, guild_id, providers
        self.items = {i["key"]: i for i in items if i["key"] not in owned}
        self.fn = None
        self.provider = providers[0]["key"] if len(providers) == 1 else None
        if self.items:
            sel = discord.ui.Select(placeholder="Pick a function", options=[
                discord.SelectOption(label=i["label"], value=i["key"], description=_price(i), emoji=i.get("emoji") or None) for i in self.items.values()])
            sel.callback = self._pick_fn
            self.add_item(sel)
        if len(providers) > 1:
            sp = discord.ui.Select(placeholder="Pay with", options=[discord.SelectOption(label=p["label"], value=p["key"]) for p in providers])
            sp.callback = self._pick_provider
            self.add_item(sp)
        if self.items and providers:
            buy = discord.ui.Button(label="Buy", style=discord.ButtonStyle.success, emoji="🛒")
            buy.callback = self._buy
            self.add_item(buy)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("This menu belongs to someone else. Run /shop yourself.", ephemeral=True)
            return False
        return True

    async def _pick_fn(self, interaction: discord.Interaction):
        self.fn = interaction.data["values"][0]
        await interaction.response.defer()

    async def _pick_provider(self, interaction: discord.Interaction):
        self.provider = interaction.data["values"][0]
        await interaction.response.defer()

    async def _buy(self, interaction: discord.Interaction):
        if not self.fn or not self.provider:
            return await interaction.response.send_message("Pick a function and how to pay first.", ephemeral=True)
        if self.provider == "paystack":
            return await interaction.response.send_modal(EmailModal(self._start))
        await interaction.response.defer(ephemeral=True)
        await self._start(interaction, None, deferred=True)

    async def _start(self, interaction: discord.Interaction, email, deferred: bool = False):
        if not deferred:
            await interaction.response.defer(ephemeral=True)
        r = await built_shop.call("checkout", function=self.fn, provider=self.provider, guild_id=str(self.guild_id),
                                  buyer_id=str(self.user_id), email=email)
        if not r or not r.get("ok"):
            return await interaction.followup.send((r or {}).get("message") or "The shop isn't reachable right now. Try again in a minute.", ephemeral=True)
        view = discord.ui.View(timeout=1800)
        view.add_item(discord.ui.Button(label="Pay now", style=discord.ButtonStyle.link, url=r["url"], emoji="💳"))
        done = discord.ui.Button(label="I've paid", style=discord.ButtonStyle.success, emoji="✅")
        sale, guild_id = r["sale"], self.guild_id

        async def check(i: discord.Interaction):
            await i.response.defer(ephemeral=True)
            c = await built_shop.call("confirm", sale=str(sale))
            if c and c.get("paid"):
                built_shop.forget(guild_id)
                return await i.followup.send("Paid. The function is unlocked for this server.", ephemeral=True)
            await i.followup.send("No payment seen yet. If you just paid, try again in a minute.", ephemeral=True)

        done.callback = check
        view.add_item(done)
        await interaction.followup.send("Pay on the secure page, then come back and press **I've paid**.", view=view, ephemeral=True)


class ShopCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="shop", description="Buy functions for this server")
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(manage_guild=True)
    async def shop(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        cat = await built_shop.catalog()
        if not cat or not cat.get("ok") or not cat.get("items"):
            return await interaction.followup.send("Nothing is on sale in this bot right now.", ephemeral=True)
        owned = await built_shop.bought(interaction.guild.id) or []
        lines = [("✅ " if i["key"] in owned else "🛒 ") + f"**{i['label']}** · {_price(i)}" for i in cat["items"]]
        if not cat.get("providers"):
            lines.append("\nPayments aren't set up yet. Ask the bot's owner.")
        view = ShopView(interaction.user.id, interaction.guild.id, cat["items"], owned, cat.get("providers", []))
        await interaction.followup.send("## Shop\n" + "\n".join(lines), view=view if view.children else None, ephemeral=True)


async def setup(bot):
    await bot.add_cog(ShopCog(bot))
