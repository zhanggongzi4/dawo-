#include "sonar_packet.h"

static void put_le(uint8_t *out, uint32_t value, unsigned int bytes)
{
    while (bytes-- != 0U) {
        *out++ = (uint8_t)value;
        value >>= 8;
    }
}

uint16_t sonar_crc_byte(uint16_t crc, uint8_t value)
{
    /* 每次更新半字节，减少分段 DMA 之间的空闲时间。 */
    static const uint16_t lut[16] = {
        0x0000U, 0x1021U, 0x2042U, 0x3063U, 0x4084U, 0x50A5U, 0x60C6U, 0x70E7U,
        0x8108U, 0x9129U, 0xA14AU, 0xB16BU, 0xC18CU, 0xD1ADU, 0xE1CEU, 0xF1EFU,
    };
    crc ^= (uint16_t)((uint16_t)value << 8);
    crc = (uint16_t)((crc << 4) ^ lut[crc >> 12]);
    crc = (uint16_t)((crc << 4) ^ lut[crc >> 12]);
    return crc;
}

uint16_t sonar_packet_header(sonar_packet_t *packet, uint8_t version, uint16_t count, uint32_t frame_id,
                             uint32_t sample_rate_hz, uint16_t tx_index)
{
    uint16_t crc = 0xFFFFU;
    unsigned int i;
    packet->header[0] = 0xAAU;
    packet->header[1] = 0x55U;
    packet->header[2] = version;
    put_le(&packet->header[3], frame_id, 4U);
    put_le(&packet->header[7], count, 2U);
    put_le(&packet->header[9], sample_rate_hz, 4U);
    put_le(&packet->header[13], tx_index, 2U);

    /* CRC-16/CCITT-FALSE：不含同步字，包含版本到最后一个 ADC 点。 */
    for (i = 2U; i < SONAR_PACKET_HEADER_BYTES; ++i) crc = sonar_crc_byte(crc, packet->header[i]);
    return crc;
}

int sonar_packet_build(sonar_packet_t *packet, const uint16_t *samples,
                       uint32_t frame_id, uint32_t sample_rate_hz, uint16_t tx_index)
{
    uint16_t crc;
    unsigned int i;

    if (packet == 0 || samples == 0 || sample_rate_hz == 0U ||
        (tx_index >= SONAR_PACKET_SAMPLE_COUNT && tx_index != UINT16_MAX)) return -1;

    crc = sonar_packet_header(packet, 1U, SONAR_PACKET_SAMPLE_COUNT, frame_id, sample_rate_hz, tx_index);
    for (i = 0U; i < SONAR_PACKET_SAMPLE_COUNT; ++i) {
        crc = sonar_crc_byte(crc, (uint8_t)samples[i]);
        crc = sonar_crc_byte(crc, (uint8_t)(samples[i] >> 8));
    }
    put_le(packet->crc, crc, 2U);
    return 0;
}
