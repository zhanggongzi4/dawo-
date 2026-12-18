#include "sonar_packet.h"
#include <assert.h>
#include <string.h>

/* 独立的 PC 端协议自检，不加入 Keil，也不接触板卡。 */
int main(void)
{
    static uint16_t samples[SONAR_PACKET_SAMPLE_COUNT];
    const uint8_t expected_header[] = {
        0xAA, 0x55, 0x01, 0x12, 0x34, 0x56, 0x78, 0x00, 0x10,
        0xC0, 0x27, 0x09, 0x00, 0xFF, 0xFF
    };
    sonar_packet_t packet;
    uint32_t i;

    for (i = 0; i < SONAR_PACKET_SAMPLE_COUNT; ++i) samples[i] = (uint16_t)i;

    assert(sizeof(packet.header) + SONAR_PACKET_PAYLOAD_BYTES + sizeof(packet.crc) == 8209U);
    assert(sonar_packet_build(&packet, samples, 0x78563412U, 600000U, UINT16_MAX) == 0);
    assert(sizeof(packet.header) == sizeof(expected_header));
    assert(memcmp(packet.header, expected_header, sizeof(expected_header)) == 0);
    /* 用独立的 CRC-16/CCITT-FALSE 参考实现得到 0xE240。 */
    assert(packet.crc[0] == 0x40U && packet.crc[1] == 0xE2U);
    assert(sonar_packet_build(&packet, samples, 0U, 300000U, 4095U) == 0);
    assert(packet.header[9] == 0xE0U && packet.header[10] == 0x93U && packet.header[11] == 0x04U);
    assert(packet.header[13] == 0xFFU && packet.header[14] == 0x0FU);
    assert(sonar_packet_build(&packet, samples, 0U, 300000U, 4096U) == -1);
    assert(sonar_packet_build(&packet, samples, 0U, 0U, UINT16_MAX) == -1);
    return 0;
}
