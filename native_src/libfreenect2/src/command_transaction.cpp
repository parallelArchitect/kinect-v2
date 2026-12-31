/* Modified for KinectTrace distribution, 2026: this notice was added. Earlier upstream changes to this file have not been independently established. */
/*
 * This file is part of the OpenKinect Project. http://www.openkinect.org
 *
 * Copyright (c) 2011 individual OpenKinect contributors. See the CONTRIB file
 * for details.
 *
 * This code is licensed to you under the terms of the Apache License, version
 * 2.0, or, at your option, the terms of the GNU General Public License,
 * version 2.0. See the APACHE20 and GPL2 files for the text of the licenses,
 * or the following URLs:
 * http://www.apache.org/licenses/LICENSE-2.0
 * http://www.gnu.org/licenses/gpl-2.0.txt
 *
 * If you redistribute this file in source form, modified or unmodified, you
 * may:
 *   1) Leave this header intact and distribute it under the same terms,
 *      accompanying it with the APACHE20 and GPL20 files, or
 *   2) Delete the Apache 2.0 clause and accompany it with the GPL2 file, or
 *   3) Delete the GPL v2 clause and accompany it with the APACHE20 file
 * In all cases you must keep the copyright notice intact and include a copy
 * of the CONTRIB file.
 *
 * Binary distributions must follow the binary distribution requirements of
 * either License.
 */

/** @file command_transaction.cpp Protocol transactions for device. */

#include <libfreenect2/protocol/command_transaction.h>
#include <libfreenect2/logging.h>
#include <libfreenect2/usb/error.h>

#include <cstring>
#include <chrono>
#include <cstdlib>
#include <fstream>
#include <iomanip>
#include <mutex>
#include <sstream>
#include <stdint.h>

namespace libfreenect2
{
namespace protocol
{
namespace
{
// Optional raw command evidence, independent of any application log formatter.
// The path is selected explicitly by the examiner before process startup.
std::mutex& traceMutex() { static std::mutex mutex; return mutex; }
uint64_t monotonicNs()
{
  return static_cast<uint64_t>(std::chrono::duration_cast<std::chrono::nanoseconds>(
    std::chrono::steady_clock::now().time_since_epoch()).count());
}
std::string hexBytes(const unsigned char* data, size_t size)
{
  static const char digits[] = "0123456789abcdef";
  std::string out;
  out.reserve(size * 2);
  for (size_t i = 0; i < size; ++i)
  {
    out += digits[data[i] >> 4];
    out += digits[data[i] & 15];
  }
  return out;
}
uint32_t commandId(const CommandBase& command)
{
  uint32_t id = 0;
  if (command.size() >= 16)
    std::memcpy(&id, command.data() + 12, sizeof(id));
  return id;
}
void traceTransaction(const CommandBase& command, const char* result)
{
  const char* file = std::getenv("KINECTTRACE_USB_COMMAND_JSONL");
  if (!file || !*file) return;
  std::lock_guard<std::mutex> guard(traceMutex());
  std::ofstream out(file, std::ios::app | std::ios::binary);
  if (!out) { LOG_ERROR << "cannot open USB command evidence path"; return; }
  out << "{\"event\":\"usb_command_result\",\"sequence\":" << command.sequence()
      << ",\"command_id\":" << commandId(command)
      << ",\"result\":\"" << result << "\",\"monotonic_ns\":" << monotonicNs()
      << "}\n";
  out.flush();
  if (!out) LOG_ERROR << "failed to flush USB command result";
}
void traceTransfer(uint32_t sequence, uint32_t command_id, const char* stage,
                   int endpoint, unsigned requested, int transferred, int status,
                   uint64_t start_ns, uint64_t end_ns,
                   const unsigned char* bytes, size_t byte_count)
{
  const char* file = std::getenv("KINECTTRACE_USB_COMMAND_JSONL");
  if (file == NULL || *file == '\0')
    return;
  std::lock_guard<std::mutex> guard(traceMutex());
  std::ofstream out(file, std::ios::app | std::ios::binary);
  if (!out)
  {
    LOG_ERROR << "cannot open USB command evidence path";
    return;
  }
  out << "{\"event\":\"usb_command_transfer\",\"sequence\":" << sequence
      << ",\"command_id\":" << command_id << ",\"stage\":\"" << stage
      << "\",\"endpoint\":" << endpoint << ",\"requested_bytes\":" << requested
      << ",\"transferred_bytes\":" << transferred << ",\"libusb_status\":" << status
      << ",\"start_monotonic_ns\":" << start_ns << ",\"end_monotonic_ns\":" << end_ns
      << ",\"payload_hex\":\"" << hexBytes(bytes, byte_count) << "\"}\n";
  out.flush();
  if (!out)
    LOG_ERROR << "failed to flush USB command evidence";
}
} // namespace

CommandTransaction::CommandTransaction(libusb_device_handle* handle, int inbound_endpoint,
                                       int outbound_endpoint)
    : handle_(handle), inbound_endpoint_(inbound_endpoint), outbound_endpoint_(outbound_endpoint),
      timeout_(1000)
{
}

CommandTransaction::~CommandTransaction() {}

bool CommandTransaction::execute(const CommandBase& command, Result& result)
{
  result.resize(command.maxResponseLength());
  response_complete_result_.resize(ResponseCompleteLength);

  // send command
  if (!send(command))
  {
    traceTransaction(command, "SEND_FAILED");
    return false;
  }

  // receive response data
  if (command.maxResponseLength() > 0)
  {
    if (!receive(result, command.minResponseLength(), command.sequence(),
                 commandId(command),
                 "response_data"))
    {
      traceTransaction(command, "RESPONSE_DATA_FAILED");
      return false;
    }
    if (isResponseCompleteResult(result, command.sequence()))
    {
      LOG_ERROR << "received premature response complete!";
      traceTransaction(command, "PREMATURE_COMPLETE");
      return false;
    }
  }

  // receive response complete
  if (!receive(response_complete_result_, ResponseCompleteLength, command.sequence(),
               commandId(command),
               "response_complete"))
  {
    traceTransaction(command, "RESPONSE_COMPLETE_TRANSFER_FAILED");
    return false;
  }
  if (!isResponseCompleteResult(response_complete_result_, command.sequence()))
  {
    LOG_ERROR << "missing response complete!";
    traceTransaction(command, "RESPONSE_COMPLETE_INVALID");
    return false;
  }

  traceTransaction(command, "COMPLETE");
  return true;
}

bool CommandTransaction::send(const CommandBase& command)
{
  int transferred_bytes = 0;
  uint32_t command_id = 0;
  if (command.size() >= 16)
    std::memcpy(&command_id, command.data() + 12, sizeof(command_id));
  const uint64_t start_ns = monotonicNs();
  int r = libusb_bulk_transfer(handle_, outbound_endpoint_, const_cast<uint8_t*>(command.data()),
                               command.size(), &transferred_bytes, timeout_);
  const uint64_t end_ns = monotonicNs();
  traceTransfer(command.sequence(), command_id, "send", outbound_endpoint_, command.size(),
                transferred_bytes, r, start_ns, end_ns, command.data(), command.size());

  if (r != LIBUSB_SUCCESS)
  {
    LOG_ERROR << "bulk transfer failed: " << usb::formatLibusbError(r);
    return false;
  }

  if ((size_t)transferred_bytes != command.size())
  {
    LOG_ERROR << "sent number of bytes differs from expected number! expected: " << command.size()
              << " got: " << transferred_bytes;
    return false;
  }

  return true;
}

bool CommandTransaction::receive(CommandTransaction::Result& result, uint32_t min_length,
                                 uint32_t sequence, uint32_t command_id, const char* stage)
{
  int length = 0;
  const size_t capacity = result.size();
  unsigned char* buffer = result.empty() ? NULL : &result[0];

  const uint64_t start_ns = monotonicNs();
  int r = libusb_bulk_transfer(handle_, inbound_endpoint_, buffer, static_cast<int>(capacity),
                               &length, timeout_);
  const uint64_t end_ns = monotonicNs();
  const size_t safe_bytes = r == LIBUSB_SUCCESS && length > 0 && static_cast<size_t>(length) <= capacity
                                ? static_cast<size_t>(length) : 0;
  traceTransfer(sequence, command_id, stage, inbound_endpoint_, static_cast<unsigned>(capacity),
                length, r, start_ns, end_ns, buffer, safe_bytes);

  if (r != LIBUSB_SUCCESS)
  {
    LOG_ERROR << "bulk transfer failed: " << usb::formatLibusbError(r);
    return false;
  }

  if (length < 0 || static_cast<size_t>(length) > capacity)
  {
    LOG_ERROR << "bulk transfer returned invalid length: " << length;
    return false;
  }

  result.resize(static_cast<size_t>(length));

  if ((uint32_t)length < min_length)
  {
    LOG_ERROR << "bulk transfer too short! expected at least: " << min_length
              << " got : " << length;
    return false;
  }

  return true;
}

bool CommandTransaction::isResponseCompleteResult(CommandTransaction::Result& result,
                                                  uint32_t sequence)
{
  if (result.size() == ResponseCompleteLength)
  {
    uint32_t data[ResponseCompleteLength / sizeof(uint32_t)];
    std::memcpy(data, &result[0], sizeof(data));

    if (data[0] == ResponseCompleteMagic)
    {
      if (data[1] != sequence)
      {
        LOG_ERROR << "response complete with wrong sequence number! expected: " << sequence
                  << " got: " << data[1];
      }
      return data[1] == sequence;
    }
  }

  return false;
}

} /* namespace protocol */
} /* namespace libfreenect2 */
