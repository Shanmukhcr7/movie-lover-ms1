from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
import pytz
from app.config import Config
from app.main import run_job
from app.movie_sync import run_movie_sync
from app.utils import logger

def start_scheduler():
    scheduler = BlockingScheduler()
    
    ist = pytz.timezone('Asia/Kolkata')
    logger.info("Starting scheduler. News job: 9:00 AM, 3:00 PM, 9:00 PM IST. Movie sync job: 12:00 AM (midnight) IST.")
    
    # Run news once immediately on startup
    try:
        logger.info("Triggering initial startup news run...")
        run_job()
    except Exception as e:
        logger.error(f"Initial news run failed: {e}")

    # Run movie backfill/sync once on startup if enabled
    if Config.ENABLE_MOVIE_SYNC and Config.MOVIE_SYNC_ON_STARTUP:
        try:
            logger.info("Triggering initial startup movie sync...")
            run_movie_sync()
        except Exception as e:
            logger.error(f"Initial movie sync failed: {e}")

    # Schedule the news job (9 AM, 3 PM, 9 PM IST)
    news_trigger = CronTrigger(hour='9,15,21', minute='0', timezone=ist)
    scheduler.add_job(run_job, news_trigger, id="news_job")

    # Schedule the daily midnight movie sync job (12:00 AM IST)
    if Config.ENABLE_MOVIE_SYNC:
        movie_trigger = CronTrigger(hour='0', minute='0', timezone=ist)
        scheduler.add_job(run_movie_sync, movie_trigger, id="movie_sync_job")
    
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        logger.info("Scheduler stopped.")

if __name__ == "__main__":
    start_scheduler()
