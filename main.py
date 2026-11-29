from helper import history
from helper import web_server
from helper.scheduler import MyScheduler

history.load()  # before the scheduler, which seeds the LCD graph from it
scheduler = MyScheduler()
web_server.start(heating=scheduler)

try:
    scheduler.start()
except KeyboardInterrupt:
    pass
finally:
    scheduler.stop()
