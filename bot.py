import asyncio
import logging
import os
from pathlib import Path
from urllib.parse import urlparse

import lolka
from dotenv import load_dotenv

load_dotenv()
TOKEN = os.getenv("LOLKA_BOT_TOKEN")
MUSIC_DIR = Path(os.getenv("MUSIC_DIR", "music")).resolve()
DEFAULT_VOLUME = int(os.getenv("DEFAULT_VOLUME", "70"))

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
log = logging.getLogger("KROVEN-MUSIC")

intents = lolka.Intents.default()
intents.message_content = True
bot = lolka.Bot(command_prefix="!", intents=intents)

queues = {}
current_tracks = {}
volumes = {}

def queue_for(guild_id):
    return queues.setdefault(guild_id, [])

def resolve_track(value):
    value = value.strip()
    parsed = urlparse(value)
    if parsed.scheme or parsed.netloc:
        if parsed.scheme != "https" or not parsed.netloc:
            raise ValueError("Разрешены только прямые HTTPS-ссылки на аудиопотоки.")
        return value, parsed.path.rsplit("/", 1)[-1] or parsed.netloc

    candidate = (MUSIC_DIR / Path(value).name).resolve()
    if candidate.parent != MUSIC_DIR or not candidate.is_file():
        raise ValueError(f"Файл не найден. Положи его в папку music/: {MUSIC_DIR}")
    if candidate.suffix.lower() not in {".mp3", ".wav", ".ogg", ".opus", ".flac", ".m4a", ".webm"}:
        raise ValueError("Формат не поддерживается. Используй MP3, WAV, OGG, OPUS, FLAC, M4A или WEBM.")
    return str(candidate), candidate.name

async def play_next(guild):
    guild_id = guild.id
    vc = guild.voice_client
    if vc is None or vc.is_playing() or vc.is_paused():
        return
    items = queue_for(guild_id)
    if not items:
        current_tracks.pop(guild_id, None)
        return

    source_path, title = items.pop(0)
    current_tracks[guild_id] = title
    volume = volumes.get(guild_id, DEFAULT_VOLUME) / 100
    try:
        audio = lolka.PCMVolumeTransformer(
            lolka.FFmpegPCMAudio(source_path, options="-vn"),
            volume=volume,
        )
        loop = bot.loop

        def after_track(error):
            if error:
                log.error("Playback error: %s", error)
            loop.call_soon_threadsafe(lambda: asyncio.create_task(play_next(guild)))

        vc.play(audio, after=after_track)
        log.info("Playing %s in guild %s", title, guild_id)
    except Exception:
        log.exception("Could not start track")
        await play_next(guild)

@bot.event
async def on_ready():
    MUSIC_DIR.mkdir(parents=True, exist_ok=True)
    log.info("KROVEN MUSIC connected as %s", bot.user)

@bot.slash_command(name="join", description="Подключить KROVEN MUSIC к твоему голосовому каналу")
async def join(ctx: lolka.ApplicationContext):
    if ctx.guild is None:
        return await ctx.respond("Команда доступна только на сервере.", ephemeral=True)
    voice = getattr(ctx.author, "voice", None)
    channel = getattr(voice, "channel", None) if voice else None
    if channel is None:
        return await ctx.respond("Сначала зайди в голосовой канал.", ephemeral=True)
    vc = ctx.guild.voice_client
    if vc is None:
        await channel.connect()
    elif vc.channel != channel:
        await vc.move_to(channel)
    await ctx.respond(f"**KROVEN MUSIC** подключился к **{channel.name}**.")

@bot.slash_command(name="play", description="Добавить аудиофайл или прямой HTTPS-аудиопоток")
async def play(ctx: lolka.ApplicationContext, track: str):
    if ctx.guild is None:
        return await ctx.respond("Команда доступна только на сервере.", ephemeral=True)
    voice = getattr(ctx.author, "voice", None)
    channel = getattr(voice, "channel", None) if voice else None
    if channel is None:
        return await ctx.respond("Зайди в голосовой канал перед запуском музыки.", ephemeral=True)
    try:
        source, title = resolve_track(track)
    except ValueError as exc:
        return await ctx.respond(str(exc), ephemeral=True)
    vc = ctx.guild.voice_client
    if vc is None:
        vc = await channel.connect()
    elif vc.channel != channel:
        await vc.move_to(channel)
    items = queue_for(ctx.guild.id)
    items.append((source, title))
    await ctx.respond(f"Добавлено в очередь: **{title}**. Позиция: **{len(items)}**.")
    if not vc.is_playing() and not vc.is_paused():
        await play_next(ctx.guild)

@bot.slash_command(name="pause", description="Поставить музыку на паузу")
async def pause(ctx: lolka.ApplicationContext):
    vc = ctx.guild.voice_client if ctx.guild else None
    if vc is None or not vc.is_playing():
        return await ctx.respond("Сейчас музыка не воспроизводится.", ephemeral=True)
    vc.pause()
    await ctx.respond("Музыка поставлена на паузу.")

@bot.slash_command(name="resume", description="Продолжить воспроизведение")
async def resume(ctx: lolka.ApplicationContext):
    vc = ctx.guild.voice_client if ctx.guild else None
    if vc is None or not vc.is_paused():
        return await ctx.respond("Музыка сейчас не на паузе.", ephemeral=True)
    vc.resume()
    await ctx.respond("Воспроизведение продолжено.")

@bot.slash_command(name="skip", description="Переключить на следующий трек")
async def skip(ctx: lolka.ApplicationContext):
    vc = ctx.guild.voice_client if ctx.guild else None
    if vc is None or not vc.is_playing():
        return await ctx.respond("Сейчас нечего пропускать.", ephemeral=True)
    vc.stop()
    await ctx.respond("Трек пропущен.")

@bot.slash_command(name="stop", description="Остановить музыку и очистить очередь")
async def stop(ctx: lolka.ApplicationContext):
    if ctx.guild is None:
        return await ctx.respond("Команда доступна только на сервере.", ephemeral=True)
    queue_for(ctx.guild.id).clear()
    vc = ctx.guild.voice_client
    if vc and (vc.is_playing() or vc.is_paused()):
        vc.stop()
    current_tracks.pop(ctx.guild.id, None)
    await ctx.respond("Воспроизведение остановлено, очередь очищена.")

@bot.slash_command(name="queue", description="Показать очередь воспроизведения")
async def queue_command(ctx: lolka.ApplicationContext):
    if ctx.guild is None:
        return await ctx.respond("Команда доступна только на сервере.", ephemeral=True)
    items = queue_for(ctx.guild.id)
    lines = [f"Сейчас: **{current_tracks.get(ctx.guild.id, 'ничего не играет')}**"]
    lines += [f"{i}. {item[1]}" for i, item in enumerate(items[:10], 1)]
    if not items:
        lines.append("Очередь пуста.")
    await ctx.respond("\\n".join(lines))

@bot.slash_command(name="nowplaying", description="Показать текущий трек")
async def nowplaying(ctx: lolka.ApplicationContext):
    title = current_tracks.get(ctx.guild.id) if ctx.guild else None
    await ctx.respond(f"Сейчас играет: **{title}**" if title else "Сейчас ничего не воспроизводится.")

@bot.slash_command(name="volume", description="Установить громкость от 1 до 100")
async def volume(ctx: lolka.ApplicationContext, level: int):
    if not 1 <= level <= 100:
        return await ctx.respond("Укажи громкость от 1 до 100.", ephemeral=True)
    if ctx.guild is None:
        return await ctx.respond("Команда доступна только на сервере.", ephemeral=True)
    volumes[ctx.guild.id] = level
    vc = ctx.guild.voice_client
    if vc and vc.source and isinstance(vc.source, lolka.PCMVolumeTransformer):
        vc.source.volume = level / 100
    await ctx.respond(f"Громкость установлена: **{level}%**.")

@bot.slash_command(name="leave", description="Отключить бота от голосового канала")
async def leave(ctx: lolka.ApplicationContext):
    if ctx.guild is None:
        return await ctx.respond("Команда доступна только на сервере.", ephemeral=True)
    vc = ctx.guild.voice_client
    queue_for(ctx.guild.id).clear()
    current_tracks.pop(ctx.guild.id, None)
    if vc:
        await vc.disconnect()
    await ctx.respond("KROVEN MUSIC отключился от голосового канала.")

if __name__ == "__main__":
    if not TOKEN:
        raise RuntimeError("Не задан LOLKA_BOT_TOKEN. Заполни файл .env.")
    MUSIC_DIR.mkdir(parents=True, exist_ok=True)
    bot.run(TOKEN)
