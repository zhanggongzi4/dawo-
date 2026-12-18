#ifndef DAWO_SONAR_PACKET_H
#define DAWO_SONAR_PACKET_H

#include <stdint.h>

#define SONAR_PACKET_SAMPLE_COUNT 4096U
#define SONAR_PACKET_HEADER_BYTES 15U
#define SONAR_PACKET_PAYLOAD_BYTES (2U * SONAR_PACKET_SAMPLE_COUNT)
#define SONAR_PACKET_CRC_BYTES 2U

typedef struct {
    uint8_t header[SONAR_PACKET_HEADER_BYTES];
    uint8_t crc[SONAR_PACKET_CRC_BYTES];
} sonar_packet_t;

/* V2 与 V1 共用头字段。返回包含版本到 tx_index 的 CRC 初值。 */
uint16_t sonar_packet_header(sonar_packet_t *packet, uint8_t version, uint16_t count, uint32_t frame_id,
                             uint32_t sample_rate_hz, uint16_t tx_index);
uint16_t sonar_crc_byte(uint16_t crc, uint8_t value);

/* 按 V1 生成帧头及 CRC；samples 提供 4096 个点，不复制或修改它。
 * sample_rate_hz 为生效频率，tx_index 从 0 起算，UINT16_MAX 表示未发射。
 * 调用方按小端字节序发送 header、samples、crc；成功返回 0，参数错误返回 -1。 */
int sonar_packet_build(sonar_packet_t *packet, const uint16_t *samples,
                       uint32_t frame_id, uint32_t sample_rate_hz, uint16_t tx_index);

#endif
