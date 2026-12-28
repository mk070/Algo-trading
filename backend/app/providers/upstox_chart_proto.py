"""Wire-compatible, deliberately minimal Upstox V3 market-data view.

Official schema: https://assets.upstox.com/feed/market-data-feed/v3/MarketDataFeed.proto
Only fields required by the *display* stream are described. Protobuf safely
ignores other fields (depth, derivatives, etc.); we never forward raw frames.
This is a data schema, not downloaded executable Python or broker SDK.
"""
from google.protobuf import descriptor_pb2, descriptor_pool, message_factory

F = descriptor_pb2.FieldDescriptorProto
P = "upstox.chart.display.v3"
d = descriptor_pb2.FileDescriptorProto(name="upstox_chart_display_v3.proto", package=P, syntax="proto3")


def message(name):
    return d.message_type.add(name=name)


def field(m, name, number, kind, nested=None, repeated=False):
    x = m.field.add(name=name, number=number, type=kind,
                    label=F.LABEL_REPEATED if repeated else F.LABEL_OPTIONAL)
    if nested:
        x.type_name = "." + P + "." + nested
    return x


def mapping(m, name, number, kind, nested=None):
    entry = m.nested_type.add(name=name.title().replace("_", "") + "Entry")
    entry.options.map_entry = True
    field(entry, "key", 1, F.TYPE_STRING)
    field(entry, "value", 2, kind, nested)
    field(m, name, number, F.TYPE_MESSAGE, m.name + "." + entry.name, repeated=True)


ltpc = message("LTPC")
field(ltpc, "ltp", 1, F.TYPE_DOUBLE)
field(ltpc, "ltt", 2, F.TYPE_INT64)
field(ltpc, "cp", 4, F.TYPE_DOUBLE)
# IEP is a google.protobuf.DoubleValue on the wire; treat the opaque
# bytes field as presence evidence only. Never interpret it as real LTP.
field(ltpc, "iep", 5, F.TYPE_BYTES)
ohlc = message("OHLC")
field(ohlc, "interval", 1, F.TYPE_STRING)
for n, name in enumerate(("open", "high", "low", "close"), 2):
    field(ohlc, name, n, F.TYPE_DOUBLE)
field(ohlc, "vol", 6, F.TYPE_INT64)
field(ohlc, "ts", 7, F.TYPE_INT64)
ohlcs = message("MarketOHLC")
field(ohlcs, "ohlc", 1, F.TYPE_MESSAGE, "OHLC", True)
for name, number in (("MarketFullFeed", 4), ("IndexFullFeed", 2)):
    m = message(name)
    field(m, "ltpc", 1, F.TYPE_MESSAGE, "LTPC")
    field(m, "marketOHLC", number, F.TYPE_MESSAGE, "MarketOHLC")
    if name == "MarketFullFeed":
        field(m, "iep", 11, F.TYPE_DOUBLE)
full = message("FullFeed")
field(full, "marketFF", 1, F.TYPE_MESSAGE, "MarketFullFeed")
field(full, "indexFF", 2, F.TYPE_MESSAGE, "IndexFullFeed")
feed = message("Feed")
field(feed, "ltpc", 1, F.TYPE_MESSAGE, "LTPC")
field(feed, "fullFeed", 2, F.TYPE_MESSAGE, "FullFeed")
# Enum values have varint wire type; use int32 to fail closed on unknown states.
info = message("MarketInfo")
mapping(info, "segmentStatus", 1, F.TYPE_INT32)
# CAS statuses are message-valued on wire; presence means do not publish
# an indicative closing auction observation as a continuous traded quote.
mapping(info, "casMarketStatus", 2, F.TYPE_BYTES)
response = message("FeedResponse")
field(response, "type", 1, F.TYPE_INT32)
mapping(response, "feeds", 2, F.TYPE_MESSAGE, "Feed")
field(response, "currentTs", 3, F.TYPE_INT64)
field(response, "marketInfo", 4, F.TYPE_MESSAGE, "MarketInfo")
pool = descriptor_pool.DescriptorPool()
pool.Add(d)
FeedResponse = message_factory.GetMessageClass(pool.FindMessageTypeByName(P + ".FeedResponse"))
