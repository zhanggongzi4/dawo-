#ifndef DAWO_SONAR_CONTROL_PROTOCOL_H
#define DAWO_SONAR_CONTROL_PROTOCOL_H

#include <stdint.h>

#define SONAR_CTRL_SYNC0 0xA5U
#define SONAR_CTRL_SYNC1 0x5AU
#define SONAR_CTRL_VERSION 1U
#define SONAR_CTRL_MAX_PAYLOAD 16U
#define SONAR_CTRL_MAX_FRAME_BYTES 26U

enum {
    SONAR_CTRL_TYPE_SET_TX = 0x01U,
    SONAR_CTRL_TYPE_SET_RX = 0x02U,
    SONAR_CTRL_TYPE_GET_CONFIG = 0x03U,
    SONAR_CTRL_TYPE_SET_RATE = 0x04U, /* 帧间更新采样率，载荷为小端32位赫兹值 */
    SONAR_CTRL_TYPE_SET_PROFILE = 0x05U, /* 激发 Hz + 模式 + 接收档 Hz */
    SONAR_CTRL_TYPE_SET_MODE = 0x06U, /* 1 浅水，2 深水 */
    SONAR_CTRL_TYPE_TRIGGER = 0x07U, /* 1 双频交替，2 固定100，3 固定600 kHz */
    SONAR_CTRL_TYPE_REPLY = 0x81U
};

enum {
    SONAR_CTRL_STATUS_OK = 0U,
    SONAR_CTRL_STATUS_INVALID_PARAM = 1U,
    SONAR_CTRL_STATUS_RX_ERROR = 2U,
    SONAR_CTRL_STATUS_TX_ERROR = 3U,
    SONAR_CTRL_STATUS_BUSY = 4U,
    SONAR_CTRL_STATUS_FORMAT_ERROR = 5U
};

typedef struct {
    uint8_t type;
    uint16_t sequence;
    uint16_t payload_length;
    uint8_t payload[SONAR_CTRL_MAX_PAYLOAD];
} sonar_ctrl_message_t;

typedef struct {
    uint8_t bytes[SONAR_CTRL_MAX_FRAME_BYTES];
    uint16_t length;
    uint16_t expected;
} sonar_ctrl_parser_t;

void sonar_ctrl_parser_init(sonar_ctrl_parser_t *parser);
/* 返回 1 表示得到完整有效消息，0 表示继续等待，负值表示丢弃了坏帧。 */
int sonar_ctrl_parser_push(sonar_ctrl_parser_t *parser, uint8_t byte,
                           sonar_ctrl_message_t *message);
/* 编码结果为完整控制帧，成功返回 0。 */
int sonar_ctrl_encode(const sonar_ctrl_message_t *message, uint8_t *bytes,
                      uint16_t capacity, uint16_t *length);

#endif
