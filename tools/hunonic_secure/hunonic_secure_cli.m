// hunonic-secure: cầu nối dòng lệnh tới libHunonicSecure (repo hunonicmqtt).
//
// Payload MQTT của Hunonic được mã hoá bằng thuật toán chỉ có trong thư viện native
// đó, nên oracle MQTT của bộ test (Python) gọi qua tiến trình này.
//
// Giao thức: mỗi dòng stdin là một object JSON, mỗi dòng stdout là một object JSON.
//   {"op":"decrypt","mode":"wifi","key":"<root_id>","b64":"<payload base64>"}
//   {"op":"decrypt","mode":"mesh","netkey":"..","appkey":"..","b64":".."}
//   {"op":"decrypt","mode":"sim","key":"<root_id>","b64":"<chuỗi payload>"}
//   {"op":"encrypt","mode":"wifi","key":"..","text":".."}       (dùng cho test)
// Trả: {"ok":true,"text":".."} | {"ok":true,"b64":".."} | {"ok":false,"error":".."}
#import <Foundation/Foundation.h>
#import "HunonicSecure.h"

static void reply(NSDictionary *object) {
    NSData *data = [NSJSONSerialization dataWithJSONObject:object options:0 error:nil];
    fwrite(data.bytes, 1, data.length, stdout);
    fputc('\n', stdout);
    fflush(stdout);
}

static NSDictionary *handle(HunonicSecure *secure, NSDictionary *request) {
    NSString *op = request[@"op"], *mode = request[@"mode"];
    NSString *key = request[@"key"] ?: @"", *b64 = request[@"b64"] ?: @"";
    if ([op isEqualToString:@"ping"]) return @{@"ok": @YES};
    if ([op isEqualToString:@"encrypt"]) {
        NSString *text = request[@"text"] ?: @"";
        NSData *cipher = nil;
        if ([mode isEqualToString:@"mesh"]) {
            cipher = [secure encryptByNetAppKey:text netKey:request[@"netkey"] ?: @"" appKey:request[@"appkey"] ?: @""];
        } else if ([mode isEqualToString:@"sim"]) {
            cipher = [secure encodeForSim:text deviceId:key];
        } else {
            cipher = [secure encryptById:text withKey:key];
        }
        return cipher ? @{@"ok": @YES, @"b64": [cipher base64EncodedStringWithOptions:0]}
                      : @{@"ok": @NO, @"error": @"encrypt failed"};
    }
    if (![op isEqualToString:@"decrypt"]) return @{@"ok": @NO, @"error": @"unknown op"};
    NSString *plain = nil;
    if ([mode isEqualToString:@"sim"]) {
        plain = [secure decodeBySim:b64 deviceRootId:key];
    } else {
        NSData *payload = [[NSData alloc] initWithBase64EncodedString:b64 options:0];
        if (!payload) return @{@"ok": @NO, @"error": @"bad base64"};
        if ([mode isEqualToString:@"mesh"]) {
            plain = [secure decryptByNetAppKey:payload netKey:request[@"netkey"] ?: @"" appKey:request[@"appkey"] ?: @""];
        } else {
            plain = [secure decryptById:payload withKey:key];
        }
    }
    return plain.length ? @{@"ok": @YES, @"text": plain} : @{@"ok": @NO, @"error": @"decrypt failed"};
}

int main(void) {
    @autoreleasepool {
        HunonicSecure *secure = [HunonicSecure new];
        if (![secure initializeWithBundleId:[secure getBundleIdentifier] ?: @""]) {
            reply(@{@"ok": @NO, @"error": @"HunonicSecure từ chối bundle id"});
            return 2;
        }
        char *line = NULL;
        size_t capacity = 0;
        while (getline(&line, &capacity, stdin) > 0) {
            @autoreleasepool {
                NSData *data = [NSData dataWithBytes:line length:strlen(line)];
                id request = [NSJSONSerialization JSONObjectWithData:data options:0 error:nil];
                @try {
                    reply([request isKindOfClass:[NSDictionary class]] ? handle(secure, request)
                                                                       : @{@"ok": @NO, @"error": @"bad json"});
                } @catch (NSException *exception) {
                    reply(@{@"ok": @NO, @"error": exception.reason ?: @"exception"});
                }
            }
        }
        free(line);
    }
    return 0;
}
