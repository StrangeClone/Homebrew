from mcp.server.fastmcp import FastMCP
from sys import argv
import json

settings_directory = argv[1]

mcp = FastMCP(name='Time tracker',
              instructions="""
This server provides a framework to keep track of in-game time during RPG games a fantasy setting with a different calendar with respect to the real world. 
Anytime the user asks to start or continue a Role Playing session, call the ```setup(settings_name)``` method to initialize the server, and then the
```set_time(minute, hour, day, month, year)``` method to bring the time tracker to the time it was when the session was interrupted.
While the session goes on, the agent should occasionally increase the time using ```increase_time(minutes, hours, days, months, years)``` method
to update the tracker
""")

class Calendar:

    def __init__(self, calendar : dict):
        self.calendar = calendar

    @property
    def year_len(self) -> int:
        return self.calendar['year_len']

    @property
    def n_months(self) -> int:
        return self.calendar['n_months']
    
    @property
    def months(self) -> list[str]:
        return self.calendar['months']
    
    @property
    def month_len(self) -> dict:
        return self.calendar['month_len']
    
    def days_from_begin(self, day : int, month : int) -> int:
        result = 0
        for i in range(month - 1):
            result += self.month_len[self.months[i]]
        return result + day
    
    @property
    def week_len(self) -> int:
        return self.calendar['week_len']
    
    @property
    def weekdays(self) -> list[str]:
        return self.calendar['weekdays']
    
    @property
    def first_day(self) -> int:
        return self.calendar['first_day']

class TimeTracker:

    current_day = 0
    current_month = 0
    current_year = 0
    current_minute_of_day = 0
    calendar : Calendar = None

    @staticmethod
    def init_calendar(settings_name : str):   
        """
        Given the name of a setting, it loads the calendar data of such setting into the server
        """
        settings_name = settings_name.capitalize()
        file_name = settings_directory + '/' + settings_name + '/' + settings_name + '.calendar.json'
        try:
            with open(file_name, 'r') as f:
                calendar = json.load(f)
            TimeTracker.calendar = Calendar(calendar)
            
        except OSError as e:
            return "File error with message" + str(e) + ": calendar file for passed setting not found. Is it possible that the setting has been " \
            "mispelled or that the file's name has wrong format (should be <settingdirectory>/<settingname>.calendar.json)?"
        except json.JSONDecodeError:
            return "JSON Decode error: syntax in the " + file_name + " file is likely to be fixed"
        
        return "Setup completed, time tracker initialized"

    def __validate_month() -> bool:
        if TimeTracker.current_month > len(TimeTracker.calendar.months):
            raise ValueError(f'Error: there\'s no such month, this calendar only has {TimeTracker.calendar.n_months} months')
        month_name = TimeTracker.calendar.months[TimeTracker.current_month - 1]
        if TimeTracker.current_day > TimeTracker.calendar.month_len[month_name]:
            raise ValueError(f'Error: month {month_name} has only {TimeTracker.calendar.month_len[month_name]} days')
        return True
    
    def __get_week_day(day : int, month : int, year : int):
        c = TimeTracker.calendar
        return (c.first_day + c.year_len * year + c.days_from_begin(day, month) - 1) % c.week_len
    
    def __format_date():
        w = TimeTracker.__get_week_day(TimeTracker.current_day, TimeTracker.current_month, TimeTracker.current_year)
        return f"{int(TimeTracker.current_minute_of_day / 60)}:{(TimeTracker.current_minute_of_day % 60):2d} of {TimeTracker.calendar.weekdays[w]} {TimeTracker.current_day} of {TimeTracker.calendar.months[TimeTracker.current_month - 1]} {TimeTracker.current_year}"
    
    @staticmethod
    def init_time(minute : int, hour : int, day : int, month : int | str, year : int):
        """
        Sets the time (minute plus hour in 24h format) and date (month can be given as number or name)
        """
        if TimeTracker.calendar == None:
            return "The server hasn't been initialized yet, you should probably run ```init_calendar``` command"

        month = month if type(month) == int else TimeTracker.calendar.months.index(month) + 1
        TimeTracker.current_minute_of_day = minute + 60 * hour

        TimeTracker.current_day = day
        TimeTracker.current_month = month
        try:
            TimeTracker.__validate_month()
        except ValueError as ex:
            return str(ex)
        TimeTracker.current_year = year

        c = TimeTracker.calendar
        return "Time is initialised as " + TimeTracker.__format_date()
    
    @staticmethod
    def increase_time(minute : int, hour : int, day : int, month : int, year : int):
        """
        Increase the tracker by the specified amount of minutes, hours, days, months, years
        """
        if TimeTracker.calendar == None:
            return "The server hasn't been initialized yet, you should probably run ```init_calendar``` command"

        TimeTracker.current_minute_of_day += minute + hour * 60
        while TimeTracker.current_minute_of_day > 24 * 60:
            TimeTracker.current_minute_of_day = TimeTracker.current_minute_of_day - 24 * 60
            TimeTracker.current_day += 1

        c = TimeTracker.calendar
        current_month = c.months[TimeTracker.current_month - 1]
        TimeTracker.current_day += day
        while TimeTracker.current_day > c.month_len[current_month]:
            TimeTracker.current_day -= c.month_len[current_month]
            TimeTracker.current_month += 1
            current_month = c.months[TimeTracker.current_month - 1]
        
        TimeTracker.current_month += month
        while TimeTracker.current_month > c.n_months:
            TimeTracker.current_month -= c.n_months
            TimeTracker.current_year += 1
        
        TimeTracker.current_year += year
        return "Time increased to " + TimeTracker.__format_date()

    @staticmethod
    def about():
        """
        Use this method to get information about the current calendar
        """
        info = 'Months:\n'
        c = TimeTracker.calendar
        for month in c.months:
            info += '- ' + month + ' with ' + str(c.month_len[month]) + ' days\n'
        info += '\nDays of week:\n'
        for day in c.weekdays:
            info += '- ' + day + '\n'
        return info
            
mcp.tool()(TimeTracker.init_calendar)
mcp.tool()(TimeTracker.init_time)
mcp.tool()(TimeTracker.increase_time)
mcp.tool()(TimeTracker.about)

if __name__ == '__main__':
    tracker = TimeTracker()

    print(TimeTracker.init_calendar('Elerin'))
    print(TimeTracker.about())
    
    mcp.run()