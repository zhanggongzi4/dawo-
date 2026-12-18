#include "sonar_control_protocol.h"

static uint16_t read_u16(const uint8_t *p)
{
    return (uint16_t)p[0] | ((uint16_t)p[1] << 8);
}

static void write_u16(uint8_t *p, uint16_t value)
{
    p[0] = (uint8_t)value;
    p[1] = (uint8_t)(value >> 8);
}

static uint16_t crc16(const uint8_t *data, uint16_t length)
{
    uint16_t crc = 0xFFFFU;
    uint16_t i;
    uint8_t bit;
    for (i = 0U; i < length; ++i) {
        crc ^= (uint16_t)data[i] << 8;
        for (bit = 0U; bit < 8U; ++bit)
            crc = (crc & 0x8000U) != 0U ? (uint16_t)((crc << 1) ^ 0x1021U) : (uint16_t)(crc << 1);
    }
    return crc;
}

void sonar_ctrl_parser_init(sonar_ctrl_parser_t *parser)
{
    if (parser != 0) {
        parser->length = 0U;
        parser->expected = 0U;
    }
}

static void parser_resync(sonar_ctrl_parser_t *parser, uint8_t byte)
{
    parser->length = byte == SONAR_CTRL_SYNC0 ? 1U : 0U;
    parser->expected = 0U;
    if (parser->length != 0U) parser->bytes[0] = byte;
}

/* 坏帧中可能已经包含下一帧的同步字，保留它以便下一字节继续解析。 */
static void parser_resync_buffer(sonar_ctrl_parser_t *parser)
{
    uint16_t start, index;

    for (start = 1U; (uint16_t)(start + 1U) < parser->length; ++start) {
        if (parser->bytes[start] == SONAR_CTRL_SYNC0 &&
            parser->bytes[start + 1U] == SONAR_CTRL_SYNC1) {
            for (index = start; index < parser->length; ++index)
                parser->bytes[index - start] = parser->bytes[index];
            parser->length = (uint16_t)(parser->length - start);
            parser->expected = 0U;
            return;
        }
    }
    if (parser->length != 0U && parser->bytes[parser->length - 1U] == SONAR_CTRL_SYNC0) {
        parser->bytes[0] = SONAR_CTRL_SYNC0;
        parser->length = 1U;
    } else {
        parser->length = 0U;
    }
    parser->expected = 0U;
}

int sonar_ctrl_parser_push(sonar_ctrl_parser_t *parser, uint8_t byte,
                           sonar_ctrl_message_t *message)
{
    uint16_t wire_crc, computed;
    uint16_t payload_length;

    if (parser == 0 || message == 0) return -1;
    if (parser->length == 0U) {
        if (byte == SONAR_CTRL_SYNC0) parser->bytes[parser->length++] = byte;
        return 0;
    }
    if (parser->length == 1U && byte != SONAR_CTRL_SYNC1) {
        parser_resync(parser, byte);
        return -1;
    }
    if (parser->length >= SONAR_CTRL_MAX_FRAME_BYTES) {
        parser_resync(parser, byte);
        return -1;
    }
    parser->bytes[parser->length++] = byte;
    if (parser->length == 8U) {
        if (parser->bytes[2] != SONAR_CTRL_VERSION) {
            parser_resync_buffer(parser);
            return -1;
        }
        payload_length = read_u16(&parser->bytes[6]);
        if (payload_length > SONAR_CTRL_MAX_PAYLOAD) {
            parser_resync_buffer(parser);
            return -1;
        }
        parser->expected = (uint16_t)(8U + payload_length + 2U);
    }
    if (parser->expected == 0U || parser->length < parser->expected) return 0;
    wire_crc = read_u16(&parser->bytes[parser->expected - 2U]);
    computed = crc16(&parser->bytes[2], (uint16_t)(parser->expected - 4U));
    if (wire_crc != computed) {
        parser_resync_buffer(parser);
        return -2;
    }
    message->type = parser->bytes[3];
    message->sequence = read_u16(&parser->bytes[4]);
    message->payload_length = read_u16(&parser->bytes[6]);
    for (payload_length = 0U; payload_length < message->payload_length; ++payload_length)
        message->payload[payload_length] = parser->bytes[8U + payload_length];
    parser->length = 0U;
    parser->expected = 0U;
    return 1;
}

int sonar_ctrl_encode(const sonar_ctrl_message_t *message, uint8_t *bytes,
                      uint16_t capacity, uint16_t *length)
{
    uint16_t total;
    uint16_t crc;
    uint16_t i;
    if (message == 0 || bytes == 0 || length == 0 ||
        message->payload_length > SONAR_CTRL_MAX_PAYLOAD) return -1;
    total = (uint16_t)(8U + message->payload_length + 2U);
    if (capacity < total) return -1;
    bytes[0] = SONAR_CTRL_SYNC0;
    bytes[1] = SONAR_CTRL_SYNC1;
    bytes[2] = SONAR_CTRL_VERSION;
    bytes[3] = message->type;
    write_u16(&bytes[4], message->sequence);
    write_u16(&bytes[6], message->payload_length);
    for (i = 0U; i < message->payload_length; ++i) bytes[8U + i] = message->payload[i];
    crc = crc16(&bytes[2], (uint16_t)(6U + message->payload_length));
    write_u16(&bytes[8U + message->payload_length], crc);
    *length = total;
    return 0;
}
