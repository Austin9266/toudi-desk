// 投递台 · 日历组件（仅 macOS）。用系统 EventKit 把日程写进 iCloud 账户下的指定日历。
// 用法：cal <请求.json>，结果以 JSON 写到标准输出。不联网，不读取邮箱或账号密码。
// 请求：{"op":"status"|"add","calendar":"求职","items":[...]}，字段说明见 calendar_export.py。
#import <Foundation/Foundation.h>
#import <EventKit/EventKit.h>
#import <objc/message.h>

static NSString *str(id v) {
    return [v isKindOfClass:[NSString class]] ? (NSString *)v : @"";
}

static NSDictionary *fail(NSString *code, NSString *detail) {
    return @{@"ok": @NO, @"code": code, @"detail": detail ?: @""};
}

static void emit(NSDictionary *d) {
    NSData *j = [NSJSONSerialization dataWithJSONObject:d options:0 error:nil];
    if (j) [[NSFileHandle fileHandleWithStandardOutput] writeData:j];
}

static NSString *errText(NSError *e) {
    return e ? [NSString stringWithFormat:@"%@ (%ld)", e.localizedDescription, (long)e.code] : @"";
}

// macOS 14 起要用“完全访问”的新接口；旧系统没有这个方法，所以运行时判断，旧 SDK 也能编译。
static BOOL requestAccess(EKEventStore *store) {
    dispatch_semaphore_t sem = dispatch_semaphore_create(0);
    __block BOOL granted = NO;
    void (^done)(BOOL, NSError *) = ^(BOOL ok, NSError *err) {
        granted = ok;
        dispatch_semaphore_signal(sem);
    };
    SEL full = NSSelectorFromString(@"requestFullAccessToEventsWithCompletion:");
    if ([store respondsToSelector:full]) {
        ((void (*)(id, SEL, id))objc_msgSend)(store, full, done);
    } else {
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wdeprecated-declarations"
        [store requestAccessToEntityType:EKEntityTypeEvent completion:done];
#pragma clang diagnostic pop
    }
    dispatch_semaphore_wait(sem, dispatch_time(DISPATCH_TIME_NOW, (int64_t)(120 * NSEC_PER_SEC)));
    return granted;
}

static NSDate *dateFrom(id v) {
    if (![v isKindOfClass:[NSArray class]]) return nil;
    NSArray *a = (NSArray *)v;
    if (a.count < 5) return nil;
    NSDateComponents *c = [[NSDateComponents alloc] init];
    c.year = [(NSNumber *)a[0] integerValue];
    c.month = [(NSNumber *)a[1] integerValue];
    c.day = [(NSNumber *)a[2] integerValue];
    c.hour = [(NSNumber *)a[3] integerValue];
    c.minute = [(NSNumber *)a[4] integerValue];
    NSCalendar *g = [[NSCalendar alloc] initWithCalendarIdentifier:NSCalendarIdentifierGregorian];
    return [g dateFromComponents:c];
}

static EKSource *findICloud(EKEventStore *store) {
    for (EKSource *s in store.sources) {
        if ((s.sourceType == EKSourceTypeCalDAV || s.sourceType == EKSourceTypeMobileMe)
            && [[s.title lowercaseString] containsString:@"icloud"]) return s;
    }
    return nil;
}

static NSArray *sourceList(EKEventStore *store) {
    NSMutableArray *out = [NSMutableArray array];
    for (EKSource *s in store.sources) {
        [out addObject:@{@"title": s.title ?: @"", @"type": @((NSInteger)s.sourceType)}];
    }
    return out;
}

static EKCalendar *findCalendar(EKEventStore *store, EKSource *source, NSString *name) {
    for (EKCalendar *c in [store calendarsForEntityType:EKEntityTypeEvent]) {
        if ([c.source.sourceIdentifier isEqualToString:source.sourceIdentifier]
            && [c.title isEqualToString:name] && c.allowsContentModifications) return c;
    }
    return nil;
}

// 其他账户（例如“我的 Mac”）里同名的日历，只用来提示，不改动。
static NSArray *sameNameElsewhere(EKEventStore *store, EKSource *source, NSString *name) {
    NSMutableArray *out = [NSMutableArray array];
    for (EKCalendar *c in [store calendarsForEntityType:EKEntityTypeEvent]) {
        if ([c.title isEqualToString:name] && ![c.source.sourceIdentifier isEqualToString:source.sourceIdentifier]) {
            [out addObject:c.source.title ?: @""];
        }
    }
    return out;
}

static void addUnique(NSMutableArray<EKEvent *> *found, EKEvent *e) {
    if (!e) return;
    for (EKEvent *x in found) {
        if (x == e) return;
        if (x.eventIdentifier && e.eventIdentifier && [x.eventIdentifier isEqualToString:e.eventIdentifier]) return;
    }
    [found addObject:e];
}

// 找上一次写入的那条：先按保存下来的标识找，找不到再按“标题 + 开始时间 + 本程序的落款”找。
static NSArray<EKEvent *> *findOld(EKEventStore *store, NSDictionary *old) {
    NSMutableArray<EKEvent *> *found = [NSMutableArray array];
    if (![old isKindOfClass:[NSDictionary class]]) return found;
    id ids = old[@"ids"];
    if ([ids isKindOfClass:[NSArray class]]) {
        for (id raw in (NSArray *)ids) {
            NSString *s = str(raw);
            if (!s.length) continue;
            addUnique(found, [store eventWithIdentifier:s]);
            for (EKCalendarItem *it in [store calendarItemsWithExternalIdentifier:s]) {
                if ([it isKindOfClass:[EKEvent class]]) addUnique(found, (EKEvent *)it);
            }
        }
    }
    if (found.count) return found;
    NSDate *st = dateFrom(old[@"start"]);
    NSString *title = str(old[@"title"]);
    if (!st || !title.length) return found;
    NSPredicate *p = [store predicateForEventsWithStartDate:[st dateByAddingTimeInterval:-60]
                                                    endDate:[st dateByAddingTimeInterval:86400]
                                                  calendars:nil];
    for (EKEvent *e in [store eventsMatchingPredicate:p]) {
        if (![e.title isEqualToString:title]) continue;
        if (fabs([e.startDate timeIntervalSinceDate:st]) > 60) continue;
        if (!e.notes || ![e.notes containsString:@"由投递台"]) continue;
        addUnique(found, e);
    }
    return found;
}

static NSDictionary *eventInfo(EKEvent *e) {
    return @{@"id": e.eventIdentifier ?: @"", @"ext": e.calendarItemExternalIdentifier ?: @""};
}

static NSDictionary *addOne(EKEventStore *store, EKCalendar *cal, NSDictionary *it) {
    NSDate *start = dateFrom(it[@"start"]);
    NSDate *end = dateFrom(it[@"end"]);
    NSString *title = str(it[@"title"]);
    if (!start || !end || !title.length) return fail(@"bad_item", @"");
    NSArray<EKEvent *> *olds = findOld(store, it[@"old"]);
    EKEvent *e = [EKEvent eventWithEventStore:store];
    e.calendar = cal;
    e.title = title;
    e.startDate = start;
    e.endDate = end;
    e.allDay = [it[@"allday"] isKindOfClass:[NSNumber class]] && [(NSNumber *)it[@"allday"] boolValue];
    if (str(it[@"location"]).length) e.location = str(it[@"location"]);
    if (str(it[@"notes"]).length) e.notes = str(it[@"notes"]);
    if (str(it[@"url"]).length) {
        NSURL *u = [NSURL URLWithString:str(it[@"url"])];
        if (u) e.URL = u;
    }
    id alarms = it[@"alarms"];
    if ([alarms isKindOfClass:[NSArray class]]) {
        for (id m in (NSArray *)alarms) {
            if ([m isKindOfClass:[NSNumber class]]) {
                [e addAlarm:[EKAlarm alarmWithRelativeOffset:-60.0 * [(NSNumber *)m doubleValue]]];
            }
        }
    }
    NSError *error = nil;
    if (![store saveEvent:e span:EKSpanThisEvent commit:NO error:&error]) {
        [store reset];
        return fail(@"save_failed", errText(error));
    }
    NSInteger removed = 0;
    for (EKEvent *o in olds) {
        NSError *re = nil;
        if ([store removeEvent:o span:EKSpanThisEvent commit:NO error:&re]) removed++;
    }
    error = nil;
    if (![store commit:&error]) {
        [store reset];
        return fail(@"save_failed", errText(error));
    }
    NSMutableDictionary *r = [NSMutableDictionary dictionaryWithDictionary:eventInfo(e)];
    r[@"ok"] = @YES;
    r[@"replaced"] = @(removed);
    return r;
}

static NSDictionary *run(NSDictionary *req) {
    NSString *op = str(req[@"op"]);
    NSString *name = str(req[@"calendar"]);
    if (!name.length) name = @"求职";

    EKAuthorizationStatus status = [EKEventStore authorizationStatusForEntityType:EKEntityTypeEvent];
    if (status == EKAuthorizationStatusDenied || status == EKAuthorizationStatusRestricted) {
        return fail(@"denied", @"");
    }
    EKEventStore *store = [[EKEventStore alloc] init];
    if ((NSInteger)status != 3) {   // 3 = 已授权（macOS 14 起为“完全访问”）；4 = 仅可添加，不够用
        if (!requestAccess(store)) return fail(@"denied", @"");
        store = [[EKEventStore alloc] init];
    }
    [store refreshSourcesIfNecessary];

    EKSource *icloud = findICloud(store);
    if (!icloud) {
        return @{@"ok": @NO, @"code": @"no_icloud", @"detail": @"", @"sources": sourceList(store)};
    }
    EKCalendar *cal = findCalendar(store, icloud, name);
    if ([op isEqualToString:@"status"]) {
        return @{@"ok": @YES, @"account": icloud.title ?: @"iCloud", @"calendar": name, @"exists": @(cal != nil),
                 @"elsewhere": sameNameElsewhere(store, icloud, name), @"sources": sourceList(store)};
    }
    if (![op isEqualToString:@"add"]) return fail(@"bad_request", @"");

    BOOL created = NO;
    if (!cal) {
        cal = [EKCalendar calendarForEntityType:EKEntityTypeEvent eventStore:store];
        cal.title = name;
        cal.source = icloud;
        NSError *error = nil;
        if (![store saveCalendar:cal commit:YES error:&error]) {
            return fail(@"create_failed", errText(error));
        }
        created = YES;
    }

    NSMutableArray *results = [NSMutableArray array];
    id items = req[@"items"];
    if ([items isKindOfClass:[NSArray class]]) {
        for (id it in (NSArray *)items) {
            if ([it isKindOfClass:[NSDictionary class]]) [results addObject:addOne(store, cal, (NSDictionary *)it)];
            else [results addObject:fail(@"bad_item", @"")];
        }
    }
    return @{@"ok": @YES, @"account": icloud.title ?: @"iCloud", @"calendar": name, @"created": @(created),
             @"results": results, @"elsewhere": sameNameElsewhere(store, icloud, name)};
}

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        if (argc != 2) return 2;
        NSData *data = [NSData dataWithContentsOfFile:[NSString stringWithUTF8String:argv[1]]];
        id req = data ? [NSJSONSerialization JSONObjectWithData:data options:0 error:nil] : nil;
        if (![req isKindOfClass:[NSDictionary class]]) {
            emit(fail(@"bad_request", @""));
            return 0;
        }
        emit(run((NSDictionary *)req));
    }
    return 0;
}
