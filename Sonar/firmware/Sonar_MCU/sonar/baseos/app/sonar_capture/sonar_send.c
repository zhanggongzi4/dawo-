#include "sonar_send.h"
#include "sonar_packet.h"
#include "bsp_tick.h"
#include "cmsis_os2.h"
#include "feature_config.h"
#include "board.h"

/* 复用 BSP 的 256 字节 TX 暂存区；115200 8N1 下每段最多约 22.3 ms。 */
#define TX_CHUNK_BYTES 256U
#define TX_CHUNK_TIMEOUT_MS 50U

static int send_chunk(const bsp_uart_t *uart, const uint8_t *bytes, uint32_t size)
{
    bsp_uart_tx_stats_t before, after;
    uint32_t started_ms;

    if (bsp_uart_get_tx_stats(uart, &before) != 0 ||
        bsp_uart_write_dma(uart, bytes, size) != (int)size) return SONAR_SEND_UART_ERROR;
    started_ms = bsp_tick_get_ms();
    while (bsp_uart_tx_dma_busy(uart) != 0) {
        if ((uint32_t)(bsp_tick_get_ms() - started_ms) >= TX_CHUNK_TIMEOUT_MS) return SONAR_SEND_TIMEOUT;
        (void)osDelay(1U);
    }
    if (bsp_uart_get_tx_stats(uart, &after) != 0 || after.error != before.error ||
        (uint32_t)(after.done - before.done) != 1U) return SONAR_SEND_UART_ERROR;
    return SONAR_SEND_OK;
}

int sonar_send_frame(const bsp_uart_t *uart, const uint16_t *samples,
                     uint16_t count, uint32_t frame_id, uint32_t sample_rate_hz, uint16_t tx_index, uint8_t version)
{
    sonar_packet_t packet;
#if !APP_SONAR_UI2
    (void)version;
#endif
#if APP_SONAR_UI2
    /* 85 对样点占 255 字节。仅采集任务使用，BSP 提交时复制，保留原始 ADC。 */
    static uint8_t block[255];
    static int calibrated;
    uint16_t crc, ntc;
    uint8_t header[SONAR_PACKET_HEADER_BYTES + 2U];
    uint32_t i, n = 0U;
    int result;
    if (count != SHALLOW_ADC_POINTS && count != DEEP_ADC_POINTS && count != SONAR_PACKET_SAMPLE_COUNT)
        return SONAR_SEND_INVALID;
    if (uart == 0 || samples == 0 || sample_rate_hz == 0U ||
        (tx_index >= count && tx_index != UINT16_MAX)) return SONAR_SEND_INVALID;
    for (i = 0; i < count; ++i)
        if (samples[i] > 4095U) return SONAR_SEND_INVALID;
    /* 回波采集结束后读独立 ADC2，V5 扩展头与样本共用 CRC。 */
    if (!calibrated) calibrated = bsp_adc_dma_calibrate(&g_board_ntc_adc) == 0;
    ntc = calibrated ? bsp_adc_read_mean(&g_board_ntc_adc) : UINT16_MAX;
    crc = sonar_packet_header(&packet, version, count, frame_id, sample_rate_hz, tx_index);
    for (i = 0; i < sizeof(packet.header); ++i) header[i] = packet.header[i];
    header[i] = (uint8_t)ntc;
    header[i+1U] = (uint8_t)(ntc >> 8);
    crc = sonar_crc_byte(sonar_crc_byte(crc, header[i]), header[i+1U]);
    result = send_chunk(uart, header, sizeof(header));
    for (i = 0; result == SONAR_SEND_OK && i < count; i += 2U) {
        uint16_t a = samples[i], b = samples[i+1U];
        block[n] = (uint8_t)a;
        block[n+1U] = (uint8_t)((a >> 8) | (b << 4));
        block[n+2U] = (uint8_t)(b >> 4);
        crc = sonar_crc_byte(crc, block[n]);
        crc = sonar_crc_byte(crc, block[n+1U]);
        crc = sonar_crc_byte(crc, block[n+2U]);
        n += 3U;
        if (n == sizeof(block) || i+2U == count) {
            result = send_chunk(uart, block, n);
            n = 0U;
        }
    }
    packet.crc[0] = (uint8_t)crc;
    packet.crc[1] = (uint8_t)(crc >> 8);
    if (result == SONAR_SEND_OK) result = send_chunk(uart, packet.crc, sizeof(packet.crc));
#else
    uint32_t offset;
    int result;
    /* STM32F103 以小端存储 uint16_t，直接把 ADC 缓冲按字节交给 BSP。 */
    const uint8_t *payload = (const uint8_t *)samples;

    if (count != SONAR_PACKET_SAMPLE_COUNT || uart == 0 || sonar_packet_build(&packet, samples, frame_id, sample_rate_hz, tx_index) != 0)
        return SONAR_SEND_INVALID;

    result = send_chunk(uart, packet.header, sizeof(packet.header));
    for (offset = 0U; result == SONAR_SEND_OK && offset < SONAR_PACKET_PAYLOAD_BYTES;
         offset += TX_CHUNK_BYTES) {
        uint32_t left = SONAR_PACKET_PAYLOAD_BYTES - offset;
        result = send_chunk(uart, payload + offset, left < TX_CHUNK_BYTES ? left : TX_CHUNK_BYTES);
    }
    if (result == SONAR_SEND_OK) result = send_chunk(uart, packet.crc, sizeof(packet.crc));
#endif
    if (result != SONAR_SEND_OK && bsp_uart_abort_tx(uart) != 0) return SONAR_SEND_ABORT_FAILED;
    return result;
}




